"""项目内字幕字体库：网页和ASS共用字体文件，不修改系统字体。"""
from pathlib import Path
from io import BytesIO
import hashlib
import json
import re
import os
import shutil
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[1]
FONT_DIR = ROOT / 'app/data/fonts'
CATALOG = Path(__file__).with_name('font_catalog.json')
MAX_FONT_BYTES = 32 * 1024 * 1024
_LOCK = threading.Lock()


def list_fonts():
    result = [{'id': 'system-yahei', 'label': '微软雅黑', 'font_name': 'Microsoft YaHei',
               'note': '系统默认', 'url': None}]
    records = json.loads(CATALOG.read_text(encoding='utf-8')) if CATALOG.is_file() else []
    for path in sorted((FONT_DIR / 'metadata').glob('custom-*.json')):
        try:
            records.append(json.loads(path.read_text(encoding='utf-8')))
        except (ValueError, OSError):
            continue
    for record in records:
        filename = record.get('filename', '')
        if Path(filename).name != filename or not (FONT_DIR / filename).is_file():
            continue
        result.append({**record, 'url': '/api/drama/fonts/' + record['id'] + '/file'})
    return result


def font_path(font_id):
    record = next((f for f in list_fonts() if f['id'] == font_id and f.get('filename')), None)
    if not record:
        raise KeyError('字体不存在')
    return FONT_DIR / record['filename']


def validate_font_name(name):
    if not isinstance(name, str) or name not in {f['font_name'] for f in list_fonts()}:
        raise ValueError('请选择已安装的字幕字体，或先导入TTF/OTF字体')
    return name


def ass_font(name, bold=False):
    # libass按family+weight匹配，不能直接用完整Bold名称，否则旧FFmpeg会回退系统字体。
    record = next((f for f in list_fonts() if f['font_name'] == name), {})
    return record.get('ass_family', name), bool(bold or record.get('weight', 400) >= 700)


def renderer_font_dir():
    """旧Windows FFmpeg用窄字符接口枚举fontsdir，优先传ASCII相对路径。"""
    if not FONT_DIR.is_dir():
        return None
    try:
        relative = os.path.relpath(FONT_DIR)
        if relative.isascii():
            return relative
    except ValueError:
        pass  # 从其他盘启动时无法取得相对路径。
    if str(FONT_DIR).isascii():
        return str(FONT_DIR)
    cache = Path(tempfile.gettempdir()) / ('fenjing-fonts-' + hashlib.sha256(str(FONT_DIR).encode()).hexdigest()[:12])
    if not str(cache).isascii():
        raise RuntimeError('旧版FFmpeg需要ASCII字体路径，请从项目目录启动工作台')
    with _LOCK:
        cache.mkdir(parents=True, exist_ok=True)
        for font in list_fonts():
            if not font.get('filename'):
                continue
            source, target = FONT_DIR / font['filename'], cache / font['filename']
            if not target.is_file() or (source.stat().st_size, source.stat().st_mtime_ns) != (target.stat().st_size, target.stat().st_mtime_ns):
                temp = target.with_suffix('.partial')
                shutil.copy2(source, temp)
                temp.replace(target)
    return str(cache)


def import_font(filename, data):
    suffix = Path(filename or '').suffix.lower()
    if suffix not in {'.ttf', '.otf'} or not data or len(data) > MAX_FONT_BYTES:
        raise ValueError('请选择不超过32MB的TTF或OTF字体文件')
    try:
        from fontTools.ttLib import TTFont
        with TTFont(BytesIO(data), lazy=False) as font:
            if 'fvar' in font:
                raise ValueError('请导入静态TTF/OTF字体；可变字体请先导出固定字重版本')
            if not font.getBestCmap() or not any(t in font for t in ('glyf', 'CFF ', 'CFF2')):
                raise ValueError('字体缺少有效字形')
            table = font['name']
            name = table.getDebugName(16) or table.getDebugName(1)
            if not name or len(name) > 100 or re.search(r'[,\r\n{}\\";]', name):
                raise ValueError('字体内部名称不支持字幕渲染')
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('无法读取字体，请选择有效的TTF/OTF文件') from exc
    digest = hashlib.sha256(data).hexdigest()
    with _LOCK:
        for record in list_fonts():
            if record.get('sha256') == digest:
                return record
            if record['font_name'] == name:
                raise ValueError('已存在同名字体，请直接选择已有字体，避免预览和导出混用版本')
        FONT_DIR.mkdir(parents=True, exist_ok=True)
        font_id = 'custom-' + digest[:20]
        target = FONT_DIR / (font_id + suffix)
        target.write_bytes(data)
        record = {'id': font_id, 'label': name, 'font_name': name, 'filename': target.name,
                  'sha256': digest, 'note': '本地导入', 'custom': True}
        metadata = FONT_DIR / 'metadata'
        metadata.mkdir(exist_ok=True)
        (metadata / (font_id + '.json')).write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
        return {**record, 'url': '/api/drama/fonts/' + font_id + '/file'}
