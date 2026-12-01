"""Provision the local Windows x64 runtime without modifying system PATH."""
from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.request import Request, urlopen
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from engine import ffmpeg_tools as ff

ARCHIVE = 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip'


def run(*args):
    subprocess.run([str(arg) for arg in args], cwd=ROOT, check=True)


def download(url):
    return urlopen(Request(url, headers={'User-Agent': 'FenJing-Setup/1.0'}), timeout=120)


def install_ffmpeg():
    try:
        return ff.ffmpeg_bin(), ff.ffprobe_bin()
    except ff.FFmpegNotFound:
        pass
    print('正在下载 FFmpeg 和 ffprobe，并校验 SHA-256…', flush=True)
    with download(ARCHIVE + '.sha256') as response:
        checksum = response.read(256).decode('ascii').strip().partition(' ')[0].lower()
    if len(checksum) != 64 or any(c not in '0123456789abcdef' for c in checksum):
        raise ValueError('FFmpeg 发布方返回了无效校验值')
    destination = ff.LOCAL_FFMPEG_BIN
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
        staging = Path(folder)
        archive = staging / 'ffmpeg.zip'
        digest = hashlib.sha256()
        with download(ARCHIVE) as response, archive.open('wb') as output:
            while block := response.read(1024 * 1024):
                digest.update(block)
                output.write(block)
        if digest.hexdigest() != checksum:
            raise ValueError('FFmpeg 下载校验失败，请重新运行安装')
        with ZipFile(archive) as zip_file:
            names = zip_file.namelist()
            for filename in ('ffmpeg.exe', 'ffprobe.exe'):
                member, = [name for name in names if name.endswith('/bin/' + filename)]
                with zip_file.open(member) as source, (staging / filename).open('wb') as output:
                    shutil.copyfileobj(source, output)
                run(staging / filename, '-hide_banner', '-version')
            for filename in ('ffmpeg.exe', 'ffprobe.exe'):
                target = destination / filename
                if not target.exists():
                    (staging / filename).replace(target)
    return ff.ffmpeg_bin(), ff.ffprobe_bin()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--without-asr', action='store_true', help='先跳过语音模型下载')
    args = parser.parse_args()
    if os.name != 'nt' or platform.machine().upper() not in {'AMD64', 'X86_64'}:
        parser.error('此安装器面向 Windows x64。其他环境请手动安装 Python 和 FFmpeg。')
    if sys.version_info[:2] not in {(3, 11), (3, 12)} or sys.maxsize <= 2**32:
        parser.error('请使用 64 位 Python 3.11 或 3.12 运行安装器。')
    python = ROOT / '.venv' / 'Scripts' / 'python.exe'
    if not python.is_file():
        run(sys.executable, '-m', 'venv', ROOT / '.venv')
    if not python.is_file():
        raise RuntimeError('Python 虚拟环境未创建成功')
    run(python, '-X', 'utf8', '-m', 'pip', 'install', '--disable-pip-version-check', '-r', ROOT / 'requirements.txt')
    ffmpeg, ffprobe = install_ffmpeg()
    encoders = ff.run([ffmpeg, '-hide_banner', '-encoders'], capture=True).stdout
    filters = ff.run([ffmpeg, '-hide_banner', '-filters'], capture=True).stdout
    if 'libx264' not in encoders or 'subtitles' not in filters:
        raise RuntimeError('FFmpeg 需包含 libx264 编码器和 subtitles 滤镜。请配置完整的 FFmpeg 构建。')
    run(ffprobe, '-hide_banner', '-version')
    if not args.without_asr:
        run(python, '-X', 'utf8', ROOT / 'tools/download_asr.py', 'small')
    ready = ROOT / '.deps' / 'installed'
    ready.parent.mkdir(parents=True, exist_ok=True)
    ready.touch()
    print('安装完成。双击「启动AI剪辑.bat」打开工作台。', flush=True)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f'安装未完成：{exc}', file=sys.stderr)
        raise SystemExit(1) from exc
