"""一键剪辑：给定素材目录 + 剧情描述，自动出片。

这是给 agent 的最高层入口，agent 只需:
    auto.make_video(
        clips_dir="E:/素材/绿幕",
        script=[("坐.mp4", "主人交给我一个任务"), ...],
        out="out.mp4",
    )
"""
from __future__ import annotations

import os

from .model import Timeline, Segment, TimeRange, Transform, TextStyle, \
    VideoMaterial, TextMaterial, ChromaKey, new_id, us
from . import ffmpeg_tools as ff
from . import compose


def make_video(
    script: list[tuple],
    out: str,
    *,
    width: int = 1080,
    height: int = 1920,
    fps: int = 30,
    bg_gradient: tuple[str, str] = ("12082b", "2d1b4e"),
    bg_color: str | None = None,
    fill_ratio: float = 0.78,
    do_chroma: bool = True,
    transition: str = "fade",
    text_color: str = "#ffffff",
    text_size_ratio: float = 0.072,
    bgm: str | None = None,
    bgm_volume: float = 0.18,
    crf: int = 20,
    progress=None,
) -> str:
    """按 [(素材路径, 字幕文本, 时长秒?), ...] 自动出片。

    script 每项：
      ("a.mp4", "字幕")            → 整段用
      ("a.mp4", "字幕", 3.0)        → 只取 3 秒
      ("a.mp4", "字幕", 3.0, 1.5)   → 3 秒，1.5 倍速
    """
    tl = Timeline(width=width, height=height, fps=fps, canvas_ratio="9:16")
    if bg_gradient:
        tl.bg_gradient = bg_gradient
    elif bg_color:
        tl.bg_color = bg_color

    vt = tl.add_track("video")
    tt = tl.add_track("text")
    cursor = 0

    from . import transition as tr
    preset = tr.TRANSITION_PRESETS.get(transition, tr.TRANSITION_PRESETS["fade"])

    for i, item in enumerate(script):
        path = item[0]
        text = item[1] if len(item) > 1 else None
        dur_s = item[2] if len(item) > 2 else None
        speed = float(item[3]) if len(item) > 3 else 1.0
        if not os.path.isfile(path):
            raise FileNotFoundError(path)
        info = ff.probe(path)
        mat = VideoMaterial(id=new_id(), path=path, duration_us=info["duration_us"],
                            width=info["width"], height=info["height"],
                            has_audio=info["has_audio"])
        tl.add_material(mat)

        if dur_s is None:
            src_dur = mat.duration_us
        else:
            src_dur = min(us(dur_s), mat.duration_us)
        src_dur = max(1, src_dur)
        target_dur = int(src_dur / (speed or 1.0))

        chroma = None
        if do_chroma:
            chroma = ChromaKey(enabled=True, color="auto", similarity=0.15,
                               blend=0.08, despill=0.5, autoframe=True,
                               fill_ratio=fill_ratio)
        seg = Segment(
            material_id=mat.id,
            target=TimeRange(cursor, target_dur),
            source=TimeRange(0, src_dur),
            speed=speed or 1.0,
            chroma=chroma,
            fade_in=preset["fade_in"],
            fade_out=preset["fade_out"],
        )
        vt.add(seg)

        if text:
            st = TextStyle(font_size=int(height * text_size_ratio / 100 * 8),
                           color=text_color, bold=True,
                           stroke_width=0.08, stroke_color="#000000")
            tmat = TextMaterial(id=new_id(), text=text, style=st)
            tl.add_material(tmat)
            tt.add(Segment(material_id=tmat.id,
                           target=TimeRange(cursor, target_dur),
                           text=text, text_style=st))
        cursor += target_dur
        if progress:
            progress(i + 1, len(script))

    return compose.compose(tl, out, bgm_path=bgm, bgm_volume=bgm_volume, crf=crf)
