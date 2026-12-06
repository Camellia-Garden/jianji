"""台词本解析和保留语音时间轴的保守纠字；不生成未识别的台词。"""
from __future__ import annotations

from dataclasses import replace
from difflib import SequenceMatcher
import re
import unicodedata

MAX_BOOK_BYTES = 2 * 1024 * 1024
ALIGNMENT_VERSION = 1


def episode_number(value):
    if value.isdecimal():
        return int(value)
    digits = dict(zip('零〇一二两三四五六七八九', (0, 0, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9)))
    number, digit = 0, 0
    for char in value:
        if char in digits:
            digit = digits[char]
        elif char in '十百千':
            number += (digit or 1) * {'十': 10, '百': 100, '千': 1000}[char]
            digit = 0
        else:
            raise ValueError('无法解析集数')
    return number + digit


def parse_book(data: bytes):
    if not data or len(data) > MAX_BOOK_BYTES:
        raise ValueError('台词本不能为空，且不能超过 2 MB')
    encodings = ('utf-16',) if data.startswith((b'\xff\xfe', b'\xfe\xff')) else ('utf-8-sig', 'gb18030')
    for encoding in encodings:
        try:
            text = data.decode(encoding)
            break
        except UnicodeError:
            continue
    else:
        raise ValueError('无法读取台词本编码，请另存为 UTF-8 TXT')
    if '\x00' in text:
        raise ValueError('台词本包含无效字符，请另存为 UTF-8 TXT')
    episodes, current = {}, '*'
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        heading = re.fullmatch(r'(?:[\[【]?第\s*([\d零〇一二两三四五六七八九十百千]+)\s*集[\]】]?(?:\s+.*)?|(?:EP|Episode)\s*(\d+)(?:\s+.*)?)',
                               unicodedata.normalize('NFKC', line), re.IGNORECASE)
        if heading:
            current = str(episode_number(heading[1] or heading[2]))
            if current == '0' or current in episodes:
                raise ValueError(f'第 {number} 行集数为零或重复')
            episodes[current] = []
            continue
        match = (re.fullmatch(r'[\[【]([^\]】]{1,60})[\]】]\s*[：:]?\s*(.+)', line)
                 or re.fullmatch(r'([^：:\t]{1,60})[：:\t]\s*(.+)', line))
        speaker, speech = match.groups() if match else ('', line)
        speech = speech.strip().strip('“”"「」『』').strip()
        if not normalized(speech)[0] or len(speech) > 4000:
            raise ValueError(f'第 {number} 行台词为空或过长')
        episodes.setdefault(current, []).append({'speaker': speaker.strip(), 'text': speech, 'line': number})
    if '*' in episodes and len(episodes) > 1:
        raise ValueError('存在集数标题前的台词，请将这些台词移到对应集数下，或移除所有集数标题作为单集导入')
    if not episodes or any(not rows for rows in episodes.values()):
        raise ValueError('台词本没有有效台词，或存在空集')
    return {'encoding': encoding, 'episodes': episodes}


def normalized(text):
    """只比较文字数字，同时保存原文下标以便局部替换而不重排字幕。"""
    chars, positions = [], []
    for index, char in enumerate(text):
        for value in unicodedata.normalize('NFKC', char).casefold():
            if value.isalnum():
                chars.append(value)
                positions.append(index)
    return ''.join(chars), positions


def correct_cues(cues, lines):
    """按本集顺序对齐，仅替换有足够相邻文字支撑的小段错字。"""
    source, owners, offsets = '', [], []
    for index, cue in enumerate(cues):
        text, positions = normalized(cue.text)
        source += text
        owners.extend([index] * len(text))
        offsets.extend(positions)
    target, script_rows = '', []
    for row in lines:
        text, _ = normalized(row['text'])
        target += text
        script_rows.extend([row] * len(text))
    result = [replace(cue) for cue in cues]
    edits, matched, replacements = [], [0] * len(cues), {}
    if source and target:
        codes = SequenceMatcher(None, source, target, autojunk=False).get_opcodes()
        for kind, a, b, c, d in codes:
            if kind == 'equal':
                for index in owners[a:b]:
                    matched[index] += 1
        for code_index, (kind, a, b, c, d) in enumerate(codes):
            if kind != 'replace' or max(b - a, d - c) > 3 or abs((b - a) - (d - c)) > 1:
                continue
            if not owners[a:b] or owners[a] != owners[b - 1]:
                continue
            left = codes[code_index - 1] if code_index else None
            right = codes[code_index + 1] if code_index + 1 < len(codes) else None
            before = left[2] - left[1] if left and left[0] == 'equal' else 0
            after = right[2] - right[1] if right and right[0] == 'equal' else 0
            # 不跨越脚本整句缺失来填字；短句没有足够证据时保留原文。
            if not ((before >= 2 and after >= 2) or max(before, after) >= 6):
                continue
            context = min(before, 12) + min(after, 12)
            score = context / (context + max(b - a, d - c))
            if score < .75:
                continue
            cue_index = owners[a]
            start, end = offsets[a], offsets[b - 1] + 1
            row = script_rows[c]
            # 同一个替换不能跨脚本中两个人的发言。
            if script_rows[d - 1]['line'] != row['line']:
                continue
            _, row_positions = normalized(row['text'])
            row_start = c
            while row_start and script_rows[row_start - 1]['line'] == row['line']:
                row_start -= 1
            replacement = row['text'][row_positions[c - row_start]:row_positions[d - row_start - 1] + 1]
            replacements.setdefault(cue_index, []).append((start, end, replacement))
            edits.append({'cue_index': cue_index, 'before': cues[cue_index].text[start:end],
                          'after': replacement, 'script_line': row['line'],
                          'speaker': row['speaker'], 'score': round(score, 3)})
        for index, changes in replacements.items():
            text = result[index].text
            for start, end, replacement in sorted(changes, reverse=True):
                text = text[:start] + replacement + text[end:]
            result[index] = replace(result[index], text=text)
    review = []
    for index, cue in enumerate(cues):
        count = len(normalized(cue.text)[0])
        if count and (count < 4 or matched[index] / count < .6):
            review.append(index)
    return result, {'changes': edits, 'review_indices': review,
                    'corrected_cues': len(replacements), 'total_cues': len(cues),
                    'message': f'台词本校正 {len(replacements)} 条，{len(review)} 条匹配不足待复核'}
