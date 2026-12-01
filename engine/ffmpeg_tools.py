"""ffmpeg / ffprobe 定位与调用。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any


LOCAL_FFMPEG_BIN = Path(__file__).resolve().parents[1] / '.deps' / 'ffmpeg' / 'bin'


class FFmpegNotFound(RuntimeError):
    pass


def _resolve(cands: list[str], name: str) -> str:
    for c in cands:
        if not c:
            continue
        if os.path.isfile(c):
            return c
        w = shutil.which(c)
        if w:
            return w
    raise FFmpegNotFound(f"找不到 {name}，可通过环境变量 JY_FFMPEG / JY_FFPROBE 指定完整路径")


def ffmpeg_bin() -> str:
    return _binary('ffmpeg')


def ffprobe_bin() -> str:
    return _binary('ffprobe')


def _binary(name: str) -> str:
    filename = name + '.exe' if os.name == 'nt' else name
    return _resolve([os.environ.get(f'JY_{name.upper()}', ''), str(LOCAL_FFMPEG_BIN / filename), name], name)


def run(args: list[str], *, capture: bool = False, timeout: int = 3600) -> subprocess.CompletedProcess:
    """执行命令，失败时抛出带 stderr 的异常。"""
    cmd = [str(a) for a in args]
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=timeout,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        tail = (proc.stderr or "")[-2000:]
        raise RuntimeError(f"命令失败({proc.returncode}): {' '.join(cmd)}\n{tail}")
    return proc


def probe(path: str) -> dict[str, Any]:
    """返回媒体信息：duration_us / width / height / has_video / has_audio / fps。"""
    proc = run(
        [
            ffprobe_bin(), "-v", "error",
            "-show_format", "-show_streams",
            "-print_format", "json", path,
        ],
        capture=True,
    )
    info = json.loads(proc.stdout or "{}")
    fmt = info.get("format", {})
    streams = info.get("streams", [])

    duration = float(fmt.get("duration") or 0.0)
    width = height = 0
    has_video = has_audio = False
    fps = 0.0
    for s in streams:
        if s.get("codec_type") == "video" and not has_video:
            has_video = True
            width = int(s.get("width") or 0)
            height = int(s.get("height") or 0)
            rate = s.get("avg_frame_rate") or "0/1"
            try:
                num, den = rate.split("/")
                fps = float(num) / float(den) if float(den) else 0.0
            except Exception:
                fps = float(s.get("r_frame_rate", "0/1").split("/")[0] or 0)
        elif s.get("codec_type") == "audio":
            has_audio = True
    return {
        "path": path,
        "duration_us": int(round(duration * 1_000_000)),
        "width": width,
        "height": height,
        "fps": fps,
        "has_video": has_video,
        "has_audio": has_audio,
    }
