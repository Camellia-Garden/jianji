"""将最终结果发布到用户指定目录，任务之间使用独立子目录。"""
from datetime import datetime
from pathlib import Path
import re
import shutil
import uuid


def output_folder(directory, title, jid):
    root = Path(directory).expanduser()
    if not root.is_absolute():
        raise ValueError('输出文件夹必须是完整路径')
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError('输出位置必须是文件夹')
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', title).strip(' .')[:60] or '剪辑任务'
    folder = root / f'{name}_{datetime.now():%Y%m%d_%H%M%S}_{jid[:8]}'
    folder.mkdir(exist_ok=False)
    return str(folder)


def publish(result, directory, check_cancel):
    if not directory:
        return result
    root = Path(directory).resolve(strict=True)
    if not root.is_dir():
        raise ValueError('输出文件夹已不可用')
    updated = dict(result)
    for kind in ('srt', 'ass', 'timeline', 'video'):
        source = Path(result[kind])
        dest = root / source.name
        if dest.is_symlink():
            raise ValueError('输出位置已被替换为链接，请使用新的输出目录')
        temp = root / f'.{source.name}.{uuid.uuid4().hex}.partial'
        try:
            with source.open('rb') as reader, temp.open('xb') as writer:
                while chunk := reader.read(4 * 1024 * 1024):
                    check_cancel()
                    writer.write(chunk)
            shutil.copystat(source, temp)
            temp.replace(dest)
        finally:
            temp.unlink(missing_ok=True)
        updated[kind] = str(dest)
    return updated
