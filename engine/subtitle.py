"""字幕生成：SRT / ASS，以及 ffmpeg 烧录滤镜串构造。

ASS 用相对画布尺寸的样式，便于任意分辨率复用。
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import math
import re
import string
import unicodedata


@dataclass
class Cue:
    start_us: int
    end_us: int
    text: str
    confidence: float | None = None


@dataclass
class Word:
    start_us: int
    end_us: int
    text: str
    probability: float = 1.0


def clean_text(text: str) -> str:
    """成片排版规则；在断句/纠错之后应用，识别原文和词级时间保持不变。"""
    chars = []
    for ch in text.replace('\r\n', '\n').replace('\r', '\n'):
        if ch in ',，﹐､':
            chars.append(' ')
        elif ch in string.punctuation or unicodedata.category(ch).startswith('P'):
            continue
        else:
            chars.append(ch)
    return '\n'.join(re.sub(r'[^\S\n]+', ' ', line).strip()
                     for line in ''.join(chars).split('\n')).strip()


def display_cues(cues: list[Cue]) -> list[Cue]:
    result = []
    for cue in cues:
        text = clean_text(cue.text)
        if text:
            result.append(replace(cue, text=text))
    return result


def ass_text(text: str, width: int, height: int, x=None, y=None) -> str:
    text = text.replace('\\', '＼').replace('{', '｛').replace('}', '｝').replace('\n', r'\N')
    if x is not None and y is not None:
        text = r'{\an2\pos(' + f'{round(width*x)},{round(height*y)}' + ')}' + text
    return text


def ass_style_line(name: str, height: int, style: dict) -> str:
    """分集和对话时间线共用同一份ASS样式。"""
    from .fonts import ass_font
    font_name, bold = ass_font(style['font_name'], style['bold'])
    return (f"Style: {name},{font_name},{max(1, int(height*style['font_size_ratio']))},"
            f"{_ass_color(style['color'])},{_ass_color(style['color'])},"
            f"{_ass_color(style['outline_color'])},{_ass_color('#000000',128)},"
            f"{int(bold)},0,0,0,100,100,0,0,1,{style['outline']},{style['shadow']},2,40,40,"
            f"{int(height*style.get('margin_v_ratio', .08))},1")


def words_to_cues(words: list[Word], *, max_chars=24, pause_us=450_000,
                  max_duration_us=5_000_000) -> list[Cue]:
    """以词的实际边界断句，不跨越静音或人为延长字幕。"""
    cues, group = [], []

    def flush():
        if group:
            cues.append(Cue(group[0].start_us, group[-1].end_us,
                            "".join(w.text for w in group).strip(),
                            min(w.probability for w in group)))
            group.clear()

    previous_end = 0
    for word in sorted(words, key=lambda w: w.start_us):
        start = max(0, previous_end, int(word.start_us))
        end = int(word.end_us)
        if not word.text.strip() or end <= start:
            continue
        word = Word(start, end, word.text, word.probability)
        if group and (start - group[-1].end_us >= pause_us
                      or len("".join(w.text for w in group) + word.text) > max_chars
                      or end - group[0].start_us > max_duration_us):
            flush()
        group.append(word)
        previous_end = end
        if (re.search(r"[。！？!?；;]$", word.text.strip())
                or (re.search(r"[，,]$", word.text.strip()) and len(''.join(w.text for w in group).strip()) >= 8)):
            flush()
    flush()
    return cues


def map_cues(cues: list[Cue], *, source_start_us: int, source_duration_us: int,
             timeline_start_us: int, speed: float = 1.0) -> list[Cue]:
    if not math.isfinite(speed) or speed <= 0:
        raise ValueError("倍速必须是正数")
    result = []
    source_end = source_start_us + source_duration_us
    for cue in cues:
        start, end = max(cue.start_us, source_start_us), min(cue.end_us, source_end)
        if end > start:
            result.append(Cue(timeline_start_us + round((start - source_start_us) / speed),
                              timeline_start_us + round((end - source_start_us) / speed),
                              cue.text, cue.confidence))
    return result


def validate_cues(cues: list[Cue], duration_us: int) -> None:
    last_end = 0
    for index, cue in enumerate(cues, 1):
        if (not isinstance(cue.start_us, int) or not isinstance(cue.end_us, int)
                or cue.start_us < last_end or cue.end_us <= cue.start_us
                or cue.end_us > duration_us or not cue.text.strip()):
            raise ValueError(f"第 {index} 条字幕时间无效、重叠、超出视频，或文本为空")
        if len(cue.text) > 500:
            raise ValueError(f"第 {index} 条字幕过长")
        last_end = cue.end_us


def _ts_srt(us: int) -> str:
    ms = us // 1000
    h, ms = divmod(ms, 3600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _ts_ass(us: int) -> str:
    cs = us // 10_000  # 厘秒
    h, cs = divmod(cs, 360_000)
    m, cs = divmod(cs, 6_000)
    s, cs = divmod(cs, 100)
    return f"{h:d}:{m:02d}:{s:02d}.{cs:02d}"


def write_srt(cues: list[Cue], path: str) -> str:
    lines = []
    for i, c in enumerate(display_cues(cues), 1):
        lines.append(str(i))
        lines.append(f"{_ts_srt(c.start_us)} --> {_ts_srt(c.end_us)}")
        lines.append(c.text)
        lines.append("")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return path


def _ass_color(hex_color: str, alpha: int = 0) -> str:
    """#RRGGBB -> ASS &HAABBGGRR。"""
    h = hex_color.strip()
    if h.startswith("#"):
        h = h[1:]
    elif h.lower().startswith("0x"):
        h = h[2:]
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    if len(h) != 6:
        h = "ffffff"
    try:
        int(h, 16)
    except ValueError:
        h = "ffffff"
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def write_ass(
    cues: list[Cue],
    path: str,
    *,
    width: int,
    height: int,
    font_name: str = "Microsoft YaHei",
    font_size_ratio: float = 0.045,
    color: str = "#ffffff",
    outline: float = 2.0,
    outline_color: str = "#000000",
    margin_v_ratio: float = 0.08,
    bold: bool = False,
    position_x_ratio: float | None = None,
    position_y_ratio: float | None = None,
    shadow: float = 1.0,
) -> str:
    style_line = ass_style_line('Default', height, {
        'font_name': font_name, 'font_size_ratio': font_size_ratio, 'color': color,
        'outline_color': outline_color, 'bold': bold, 'outline': outline,
        'shadow': shadow, 'margin_v_ratio': margin_v_ratio})
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{style_line}

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    for c in display_cues(cues):
        text = ass_text(c.text, width, height, position_x_ratio, position_y_ratio)
        events.append(f"Dialogue: 0,{_ts_ass(c.start_us)},{_ts_ass(c.end_us)},Default,,0,0,0,,{text}")
    with open(path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(events) + "\n")
    return path


DEFAULT_STYLE = {"font_size_ratio": 0.04, "position_x_ratio": 0.5, "position_y_ratio": 0.92,
                 "color": "#ffffff", "outline": 2.0, "bold": True,
                 "font_name": "Microsoft YaHei", "outline_color": "#000000", "shadow": 1.0}


def normalize_style(value=None):
    if value is not None and not isinstance(value, dict):
        raise ValueError('字幕样式必须是对象')
    if set(value or {}) - set(DEFAULT_STYLE):
        raise ValueError('未知字幕样式选项')
    style = {**DEFAULT_STYLE, **(value or {})}
    for key, low, high in [('font_size_ratio', .01, .35), ('position_x_ratio', .05, .95),
                           ('position_y_ratio', .08, .98), ('outline', 0, 12), ('shadow', 0, 12)]:
        n = float(style[key])
        if not math.isfinite(n) or not low <= n <= high:
            raise ValueError('字幕样式数值超出范围：' + key)
        style[key] = n
    for key in ('color', 'outline_color'):
        if not re.fullmatch(r'#[0-9a-fA-F]{6}', str(style[key])):
            raise ValueError('字幕颜色须为六位十六进制颜色')
    from .fonts import validate_font_name
    validate_font_name(style['font_name'])
    if not isinstance(style['bold'], bool):
        raise ValueError('字幕粗体选项须为布尔值')
    return style


def burn_filter(ass_path: str) -> str:
    """生成 ffmpeg 的 subtitles 滤镜参数（路径转义）。"""
    p = ass_path.replace("\\", "/").replace(":", r"\:")
    p = p.replace("'", r"\'")
    from .fonts import renderer_font_dir
    folder = renderer_font_dir()
    if not folder:
        return f"subtitles='{p}'"
    fonts = folder.replace('\\', '/').replace(':', r'\:').replace("'", r"\'")
    return f"subtitles='{p}':fontsdir='{fonts}'"
