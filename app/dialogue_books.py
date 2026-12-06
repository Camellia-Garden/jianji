"""台词本只保存在本机数据目录，向模型只提供标识和摘要。"""
from pathlib import Path
import hashlib
import json
import re

from engine.dialogue import parse_book
from engine.drama_render import save_json


class DialogueBooks:
    def __init__(self, root):
        self.root = Path(root) / 'dialogue-books'

    def get(self, book_id):
        if not isinstance(book_id, str) or not re.fullmatch(r'[a-f0-9]{16}', book_id):
            raise ValueError('无效台词本标识')
        path = self.root / f'{book_id}.json'
        if not path.is_file():
            raise KeyError('台词本不存在，请重新导入')
        return json.loads(path.read_text(encoding='utf-8'))

    @staticmethod
    def summary(book):
        episodes = sorted(int(number) for number in book['episodes'] if number != '*')
        rows = [row for values in book['episodes'].values() for row in values]
        return {'id': book['id'], 'name': book['name'], 'encoding': book['encoding'],
                'episodes': episodes, 'episode_count': len(episodes), 'line_count': len(rows),
                'single_episode': '*' in book['episodes'],
                'speakers': list(dict.fromkeys(row['speaker'] for row in rows))[:50]}

    def import_file(self, name, data):
        name = (name or '').replace('\\', '/').rsplit('/', 1)[-1]
        if Path(name).suffix.lower() != '.txt':
            raise ValueError('台词本目前支持 TXT 文件，请先另存为 TXT')
        book = {'id': hashlib.sha256(data).hexdigest()[:16], 'name': name, **parse_book(data)}
        save_json(self.root / f"{book['id']}.json", book)
        return self.summary(book)

    def list(self):
        books = []
        for path in self.root.glob('*.json'):
            try:
                books.append(self.summary(self.get(path.stem)))
            except (ValueError, KeyError, OSError):
                continue
        return sorted(books, key=lambda row: row['name'])
