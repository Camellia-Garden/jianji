"""高层 Python API —— agent / 其它程序可直接 import 调用，无需走命令行。

示例:
    from engine.api import Editor
    ed = Editor(width=1080, height=1920, fps=30)
    ed.add_clip("a.mp4", start=0, end=3, speed=1.2)
    ed.add_clip("b.mp4", start=2, end=8)
    ed.add_text("标题", start=0, end=3, font_size=64)
    ed.add_subtitles_from("narration.mp4")   # 自动语音识别
    ed.set_bgm("music.mp3", volume=0.2)
    ed.render("out.mp4")
    ed.export_jianying(r"D:\\wyfx\\JianyingPro Drafts", "我的草稿")
"""
from __future__ import annotations

import os

from .model import (
    Timeline, Track, Segment, TimeRange, Transform, TextStyle,
    VideoMaterial, AudioMaterial, TextMaterial, new_id, us,
)
from . import ffmpeg_tools as ff
from . import render as rd
from . import jianying as jy
from . import transcribe as tr
from . import subtitle as sub


class Editor:
    def __init__(self, width: int = 1080, height: int = 1920, fps: int = 30, ratio: str = "9:16"):
        self.tl = Timeline(width=width, height=height, fps=fps, canvas_ratio=ratio)
        self._video = self.tl.add_track("video")
        self._text = self.tl.add_track("text")
        self._audio = self.tl.add_track("audio")
        self._cursor = 0
        self._bgm = None
        self._bgm_vol = 0.25

    # ---- 画面 ----
    def add_clip(self, path, *, start=0.0, end=None, duration=None, speed=1.0,
                 volume=1.0, scale=1.0, x=0.0, y=0.0, rotation=0.0, alpha=1.0,
                 flip_h=False, flip_v=False) -> "Editor":
        if not os.path.isfile(path):
            raise FileNotFoundError(path)
        info = ff.probe(path)
        if not info["has_video"]:
            return self.add_audio_clip(path, start=start, end=end, duration=duration, volume=volume)
        mat = VideoMaterial(id=new_id(), path=path, duration_us=info["duration_us"],
                            width=info["width"], height=info["height"],
                            has_audio=info["has_audio"])
        self.tl.add_material(mat)
        speed = speed or 1.0
        if duration is not None:
            src_dur = us(duration)
        else:
            s0 = us(start)
            e0 = us(end) if end is not None else mat.duration_us
            src_dur = max(0, e0 - s0)
        target_dur = int(src_dur / speed)
        seg = Segment(
            material_id=mat.id,
            target=TimeRange(self._cursor, target_dur),
            source=TimeRange(us(start), src_dur),
            speed=speed, volume=volume,
            transform=Transform(scale=scale, x=x, y=y, rotation=rotation,
                                alpha=alpha, flip_h=flip_h, flip_v=flip_v),
        )
        self._video.add(seg)
        self._cursor += target_dur
        return self

    def add_image(self, path, *, duration=3.0) -> "Editor":
        info = ff.probe(path)
        mat = VideoMaterial(id=new_id(), path=path, duration_us=us(duration),
                            width=info["width"], height=info["height"], has_audio=False)
        self.tl.add_material(mat)
        seg = Segment(material_id=mat.id,
                      target=TimeRange(self._cursor, us(duration)),
                      source=TimeRange(0, us(duration)))
        self._video.add(seg)
        self._cursor += us(duration)
        return self

    # ---- 音频 ----
    def add_audio_clip(self, path, *, start=0.0, end=None, duration=None, volume=1.0,
                       timeline_start=None) -> "Editor":
        info = ff.probe(path)
        mat = AudioMaterial(id=new_id(), path=path, duration_us=info["duration_us"])
        self.tl.add_material(mat)
        s0 = us(start)
        e0 = us(end) if end is not None else mat.duration_us
        if duration is not None:
            dur = us(duration)
        else:
            dur = max(0, e0 - s0)
        tstart = self._cursor if timeline_start is None else us(timeline_start)
        seg = Segment(material_id=mat.id, target=TimeRange(tstart, dur),
                      source=TimeRange(s0, dur), volume=volume)
        self._audio.add(seg)
        return self

    def set_bgm(self, path, volume=0.25) -> "Editor":
        self._bgm = path
        self._bgm_vol = volume
        return self

    # ---- 文字 ----
    def add_text(self, text, *, start=0.0, end=None, duration=3.0, **style_kw) -> "Editor":
        style = TextStyle(
            font_size=int(style_kw.get("font_size", 8)),
            color=style_kw.get("color", "#ffffff"),
            alpha=float(style_kw.get("alpha", 1.0)),
            bold=bool(style_kw.get("bold", False)),
            italic=bool(style_kw.get("italic", False)),
            stroke_width=float(style_kw.get("stroke_width", 0.06)),
            stroke_color=style_kw.get("stroke_color", "#000000"),
            alignment=int(style_kw.get("alignment", 1)),
            has_shadow=bool(style_kw.get("has_shadow", False)),
        )
        mat = TextMaterial(id=new_id(), text=text, style=style)
        self.tl.add_material(mat)
        s = us(start)
        e = us(end) if end is not None else s + us(duration)
        seg = Segment(material_id=mat.id, target=TimeRange(s, e - s), text=text, text_style=style)
        self._text.add(seg)
        return self

    # ---- 自动字幕 ----
    def add_subtitles_from(self, media, *, model="tiny", language=None,
                           font_size=8, color="#ffffff"):
        cues = tr.transcribe(media, model_size=model, language=language)
        for c in cues:
            self.add_text(c.text, start=c.start_us / 1e6, end=c.end_us / 1e6,
                          font_size=font_size, color=color)
        return cues

    # ---- 输出 ----
    def render(self, out_path, *, burn_subtitles=True, crf=20, preset="medium") -> str:
        return rd.render(self.tl, out_path, bgm_path=self._bgm, bgm_volume=self._bgm_vol,
                         burn_subtitles=burn_subtitles, crf=crf, preset=preset)

    def export_jianying(self, draft_root, name) -> str:
        return jy.export(self.tl, draft_root, name)

    def save_script(self, path) -> str:
        import json
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.tl.to_dict(), f, ensure_ascii=False, indent=1)
        return path
