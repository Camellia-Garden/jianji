"""Create synthetic clips to try the workbench without using personal media."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from engine import ffmpeg_tools as ff


def make_clip(target: Path, *, frequency: int = 440, duration: int = 12):
    target.parent.mkdir(parents=True, exist_ok=True)
    ff.run([ff.ffmpeg_bin(), '-n', '-f', 'lavfi', '-i', f'testsrc2=s=640x480:r=24:d={duration}',
            '-f', 'lavfi', '-i', f'sine=frequency={frequency}:duration={duration}',
            '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
            '-shortest', '-movflags', '+faststart', target])
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', nargs='?', type=Path, default=ROOT / 'test_out' / 'demo-material')
    directory = parser.parse_args().directory
    for index, name in enumerate(('第1集01.mp4', '1 02.mp4', '第2集01.mp4')):
        make_clip(directory / name, frequency=330 + 110 * index, duration=3)
    print(f'演示素材：{directory.resolve()}（测试画面与提示音，无对白）')


if __name__ == '__main__':
    main()
