"""下载本地识别模型，不接触用户素材。使用：python tools/download_asr.py small"""
import os
import sys
from pathlib import Path

os.environ.setdefault('HF_HUB_DISABLE_XET', '1')
from faster_whisper.utils import download_model

name = sys.argv[1] if len(sys.argv) > 1 else 'small'
target = Path(__file__).resolve().parents[1] / 'engine' / 'models' / f'faster-whisper-{name}'
print(f'准备下载 {name} 到 {target}', flush=True)
download_model(name, output_dir=str(target))
print('模型下载完成', flush=True)
