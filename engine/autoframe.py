"""自动取景：探测绿幕素材中人物包围盒，用于把不同尺寸/位置的人物归一化到画布。"""
from __future__ import annotations

import json
import os
import re
import subprocess

from . import ffmpeg_tools as ff

_CACHE: dict[str, dict] = {}
_LAST_ERR: list[str] = []
_GREEN_CACHE: dict[str, str] = {}


def detect_green_color(path: str, *, samples=(0.2, 0.5, 0.8)) -> str:
    """自动检测绿幕颜色：取四角像素的中位色，返回 0xRRGGBB。"""
    if path in _GREEN_CACHE:
        return _GREEN_CACHE[path]
    info = ff.probe(path)
    dur = info["duration_us"] / 1_000_000
    vw, vh = info["width"], info["height"]
    if not (dur > 0 and vw > 20 and vh > 20):
        return "0x00FF00"

    cands = []
    for frac in samples:
        t = max(0.0, min(dur - 0.05, dur * frac))
        for (px, py) in ((2, 2), (vw - 22, 2), (2, vh - 22), (vw - 22, vh - 22)):
            try:
                proc = subprocess.run(
                    [ff.ffmpeg_bin(), "-hide_banner", "-loglevel", "error",
                     "-ss", f"{t:.3f}", "-i", path, "-vframes", "1",
                     "-vf", f"crop=16:16:{px}:{py},scale=1:1",
                     "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                    capture_output=True, timeout=60, stdin=subprocess.DEVNULL,
                )
            except Exception:
                continue
            if proc.returncode == 0 and len(proc.stdout) >= 3:
                r, g, b = proc.stdout[0], proc.stdout[1], proc.stdout[2]
                cands.append((r, g, b))
    if not cands:
        return "0x00FF00"
    # 只保留"偏绿"的样本（G 明显大于 R/B）
    greens = [c for c in cands if c[1] > 80 and c[1] > c[0] * 1.3 and c[1] > c[2] * 1.3]
    use = greens or cands
    # 取中位
    use.sort(key=lambda c: c[1])
    r, g, b = use[len(use) // 2]
    col = f"0x{r:02X}{g:02X}{b:02X}"
    _GREEN_CACHE[path] = col
    return col


def detect_foreground_bbox(path: str, *, chroma_color="0x00FF00",
                           similarity=0.15, blend=0.08,
                           samples=(0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)) -> dict | None:
    """多点采样求人物包围盒（并集），返回 {x,y,w,h} 相对原视频像素。

    失败或全绿时返回 None。
    """
    key = f"{path}|{chroma_color}|{similarity}|{blend}"
    if key in _CACHE:
        return _CACHE[key]

    info = ff.probe(path)
    dur = info["duration_us"] / 1_000_000
    vw, vh = info["width"], info["height"]
    if not (vw and vh and dur > 0):
        return None

    boxes = []
    # 多点采样 + 部分帧做并集，覆盖动作幅度
    for frac in samples:
        t = max(0.0, min(dur - 0.1, dur * frac))
        filt = (
            f"[0:v]chromakey={chroma_color}:{similarity}:{blend},alphaextract,"
            f"lut=y='if(gt(val,128),255,0)',bbox"
        )
        try:
            proc = subprocess.run(
                [ff.ffmpeg_bin(), "-hide_banner", "-ss", f"{t:.3f}", "-t", "0.6",
                 "-i", path, "-filter_complex", filt, "-f", "null", "-"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=90, stdin=subprocess.DEVNULL,
            )
        except Exception as e:  # noqa: BLE001
            _LAST_ERR.append(f"{path}@{t}: {e!r}")
            continue
        m = re.findall(r"x1:(\d+) x2:(\d+) y1:(\d+) y2:(\d+) w:(\d+) h:(\d+)", proc.stderr or "")
        if not m:
            continue
        x1, x2, y1, y2, w, h = (int(v) for v in m[-1])
        if w <= 0 or h <= 0:
            continue
        # 过滤全画布（说明抠像失效）——放宽到 99.5%，允许贴边素材
        if w >= vw * 0.995 and h >= vh * 0.995:
            continue
        boxes.append((x1, y1, x2, y2))

    if not boxes:
        return None
    x1 = min(b[0] for b in boxes)
    y1 = min(b[1] for b in boxes)
    x2 = max(b[2] for b in boxes)
    y2 = max(b[3] for b in boxes)
    res = {"x": x1, "y": y1, "w": x2 - x1, "h": y2 - y1,
           "src_w": vw, "src_h": vh}
    _CACHE[key] = res
    return res


def save_cache(path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(_CACHE, f, ensure_ascii=False, indent=1)
