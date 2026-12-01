"""把「剪辑脚本 JSON」解释为 Timeline（支持绿幕抠像/背景/转场/字幕）。

脚本示例:
{
  "output": "out.mp4",
  "width": 1080, "height": 1920, "fps": 30,
  "background": {"gradient": ["1a0b2e", "2d1b4e"]},
  "defaults": {"chroma": true, "fill_ratio": 0.85, "transition": "fade"},
  "clips": [
    {"path": "...", "start": 0, "end": 4, "text": "主人让我做一个应用"},
    {"path": "...", "start": 1, "end": 5, "speed": 1.2, "transition": "cut"}
  ],
  "texts": [
    {"text": "标题", "start": 0, "end": 3, "style": {...}}
  ],
  "bgm": "music.mp3", "bgm_volume": 0.2
}
"""
from __future__ import annotations

import os

from .model import (
    Timeline, Segment, TimeRange, Transform, TextStyle,
    VideoMaterial, AudioMaterial, TextMaterial, ChromaKey, new_id, us,
)
from . import ffmpeg_tools as ff
from . import transition as tr


def _style(d: dict | None) -> TextStyle:
    d = d or {}
    return TextStyle(
        font_size=int(d.get("font_size", 8)),
        color=d.get("color", "#ffffff"),
        alpha=float(d.get("alpha", 1.0)),
        bold=bool(d.get("bold", True)),
        italic=bool(d.get("italic", False)),
        stroke_width=float(d.get("stroke_width", 0.06)),
        stroke_color=d.get("stroke_color", "#000000"),
        alignment=int(d.get("alignment", 1)),
        line_spacing=float(d.get("line_spacing", 0.2)),
        has_shadow=bool(d.get("has_shadow", False)),
        pos_y=d.get("pos_y"),
        box=bool(d.get("box", False)),
        box_color=d.get("box_color", "#000000"),
        box_alpha=float(d.get("box_alpha", 0.6)),
    )


def build(spec: dict) -> Timeline:
    tl = Timeline(
        width=int(spec.get("width", 1080)),
        height=int(spec.get("height", 1920)),
        fps=int(spec.get("fps", 30)),
        canvas_ratio=spec.get("ratio", "9:16"),
    )
    bg = spec.get("background") or {}
    if isinstance(bg, dict):
        if bg.get("gradient"):
            tl.bg_gradient = tuple(bg["gradient"])
        elif bg.get("color"):
            tl.bg_color = bg["color"]
        elif bg.get("image"):
            tl.bg_image = bg["image"]

    defaults = spec.get("defaults") or {}
    do_chroma = bool(defaults.get("chroma", True))
    fill_ratio = float(defaults.get("fill_ratio", 0.85))
    d_trans = defaults.get("transition", "fade")

    vt = tl.add_track("video")
    tt = tl.add_track("text")

    cursor = 0
    for clip in spec.get("clips", []):
        path = clip["path"]
        if not os.path.isfile(path):
            raise FileNotFoundError(f"素材不存在: {path}")
        info = ff.probe(path)

        mat = VideoMaterial(
            id=new_id(), path=path, duration_us=info["duration_us"],
            width=info["width"], height=info["height"], has_audio=info["has_audio"],
        )
        tl.add_material(mat)

        speed = float(clip.get("speed", 1.0)) or 1.0
        s0 = us(clip.get("start", 0))
        e0 = us(clip["end"]) if "end" in clip else mat.duration_us
        src_dur = max(1, e0 - s0)
        target_dur = int(src_dur / speed)

        # 抠像
        chroma = None
        if clip.get("chroma", do_chroma):
            chroma = ChromaKey(
                enabled=True,
                color=clip.get("chroma_color", "0x00FF00"),
                similarity=float(clip.get("similarity", 0.15)),
                blend=float(clip.get("blend", 0.08)),
                despill=float(clip.get("despill", 0.5)),
                autoframe=bool(clip.get("autoframe", True)),
                fill_ratio=float(clip.get("fill_ratio", fill_ratio)),
            )

        # 转场
        tname = clip.get("transition", d_trans)
        preset = tr.TRANSITION_PRESETS.get(tname, tr.TRANSITION_PRESETS["fade"])
        fade_in = float(clip.get("fade_in", preset["fade_in"]))
        fade_out = float(clip.get("fade_out", preset["fade_out"]))
        # 第一段不淡入，最后一段不淡出（由外部统一处理也可保留）
        seg = Segment(
            material_id=mat.id,
            target=TimeRange(cursor, target_dur),
            source=TimeRange(s0, src_dur),
            speed=speed,
            volume=float(clip.get("volume", 1.0)),
            transform=Transform(
                scale=float(clip.get("scale", 1.0)),
                x=float(clip.get("x", 0.0)),
                y=float(clip.get("y", 0.0)),
                rotation=float(clip.get("rotation", 0.0)),
                alpha=float(clip.get("alpha", 1.0)),
                flip_h=bool(clip.get("flip_h", False)),
                flip_v=bool(clip.get("flip_v", False)),
            ),
            chroma=chroma,
            fade_in=fade_in,
            fade_out=fade_out,
        )
        vt.add(seg)

        # 片段附带字幕（在片段持续时间内）
        if clip.get("text"):
            st = _style(clip.get("text_style"))
            tmat = TextMaterial(id=new_id(), text=clip["text"], style=st)
            tl.add_material(tmat)
            tt.add(Segment(
                material_id=tmat.id,
                target=TimeRange(cursor, target_dur),
                text=clip["text"], text_style=st,
            ))

        cursor += target_dur

    # 独立文字轨条目
    for tx in spec.get("texts", []):
        st = _style(tx.get("style") or tx)
        mat = TextMaterial(id=new_id(), text=tx["text"], style=st)
        tl.add_material(mat)
        s = us(tx.get("start", 0))
        e = us(tx["end"]) if "end" in tx else s + us(tx.get("duration", 3))
        tt.add(Segment(material_id=mat.id, target=TimeRange(s, e - s),
                       text=tx["text"], text_style=st))

    return tl


# 保留 CLI / MCP 既有入口名称。
build_timeline = build
