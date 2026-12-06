"""本地会话记录。模型连接和密钥不进入记录。"""
from pathlib import Path
import json
import re
import time

from engine.drama_render import save_json

_EDITING_SETTINGS = {
    'title', 'output_dir', 'model', 'language', 'subtitles', 'burn_subtitles',
    'canvas', 'bgm_dir', 'bgm_ratio', 'mood', 'glossary', 'corrections',
    'subtitle_style', 'selected_episodes', 'dialogue_book_id', 'dialogue_correction',
}


def editing_settings(options: dict):
    return {key: value for key, value in options.items() if key in _EDITING_SETTINGS}


def path_for(root: Path, sid: str):
    if not re.fullmatch(r'[a-f0-9]{16}', sid):
        raise KeyError('无效的会话标识')
    return root / 'conversations' / f'{sid}.json'


def read(root: Path, sid: str):
    try:
        return json.loads(path_for(root, sid).read_text(encoding='utf-8'))
    except FileNotFoundError as exc:
        raise KeyError('会话不存在') from exc


def save(root: Path, record: dict):
    save_json(path_for(root, record['id']), record)


def create(sid: str, project_id, options: dict):
    now = time.time()
    return {'id': sid, 'title': '新对话', 'created': now, 'updated': now,
            'project_id': project_id, 'options': editing_settings(options), 'media_refs': [],
            'messages': [], 'pending': False, 'agent': None}


def summary(record: dict):
    return {key: record[key] for key in ('id', 'title', 'created', 'updated')}


def recent(root: Path):
    items = []
    for path in (root / 'conversations').glob('*.json'):
        try:
            items.append(summary(read(root, path.stem)))
        except (KeyError, ValueError, OSError):
            continue
    return sorted(items, key=lambda item: item['updated'], reverse=True)
