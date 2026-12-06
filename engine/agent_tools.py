"""AI 剪辑工具集 —— 供 LLM Function Calling 调用。

设计原则：
  - 工具描述要清楚到模型能自己编排（每个参数说明用途）
  - 所有操作作用在一个「会话级 Timeline」上，最后 render 一次出片
  - 路径可以是相对素材库的短名，也可以是绝对路径

会话状态：
  Session.timeline  当前时间线
  Session.cursor    视频主轨当前排到的时间点（微秒）
"""
from __future__ import annotations

import os
import json

from .model import (
    Timeline, Segment, TimeRange, Transform, TextStyle,
    VideoMaterial, AudioMaterial, TextMaterial, ChromaKey, new_id, us,
)
from . import ffmpeg_tools as ff
from . import compose
from . import subtitle as sub


class EditSession:
    """一个剪辑会话，持有时间线状态。"""

    def __init__(self, width=1080, height=1920, fps=30):
        self.tl = Timeline(width=width, height=height, fps=fps, canvas_ratio="9:16")
        self.tl.bg_gradient = ("12082b", "2d1b4e")
        self.vt = self.tl.add_track("video")
        self.tt = self.tl.add_track("text")
        self.at = self.tl.add_track("audio")
        self.cursor = 0
        self.bgm = None
        self.bgm_volume = 0.18
        self.media_dir = None
        self.output_dir = ''
        self.subtitle_style = sub.normalize_style()
        self.subtitle_options = {}
        self.dialogue_book = None
        self.dialogue_reviews = []

    # ---- 素材解析 ----
    def resolve(self, path: str) -> str:
        if os.path.isfile(path):
            return path
        if self.media_dir:
            cand = os.path.join(self.media_dir, path)
            if os.path.isfile(cand):
                return cand
            # 模糊匹配：去掉扩展名找同名
            base = os.path.splitext(path)[0]
            for f in os.listdir(self.media_dir):
                if os.path.splitext(f)[0] == base:
                    return os.path.join(self.media_dir, f)
        raise FileNotFoundError(f"找不到素材: {path}")

    def summary(self) -> dict:
        vids = [s for s in self.vt.segments]
        return {
            "video_clips": len(vids),
            "text_clips": len(self.tt.segments),
            "duration_sec": round(self.cursor / 1e6, 2),
            "bgm": os.path.basename(self.bgm) if self.bgm else None,
            "canvas": f"{self.tl.width}x{self.tl.height}",
        }


def build_tools(session: EditSession):
    """返回 (tools_schema, dispatch)。dispatch(name, args)->str 供模型调用。"""

    tools = [
        {
            "type": "function",
            "function": {
                "name": "add_clip",
                "description": "把一个视频素材添加到时间线末尾。可指定截取区间、倍速、是否抠绿幕。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "素材文件名或路径"},
                        "start": {"type": "number", "description": "从源素材第几秒开始，默认0"},
                        "duration": {"type": "number", "description": "取多少秒，默认整段"},
                        "speed": {"type": "number", "description": "倍速，1=正常，2=两倍速，0.5=慢放"},
                        "chroma": {"type": "boolean", "description": "是否绿幕抠像，普通视频默认false"},
                        "subtitle": {"type": "string", "description": "这一镜头的字幕文本（可选）"},
                    },
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "add_subtitle",
                "description": "在指定时间范围叠加一条文字/字幕（与镜头无关的独立文字）。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string"},
                        "start": {"type": "number", "description": "时间线起点秒"},
                        "end": {"type": "number", "description": "时间线终点秒"},
                        "color": {"type": "string", "description": "十六进制颜色，如 #ffe066"},
                        "size": {"type": "number", "minimum": .01, "maximum": .35, "description": "字号占画面高度的比例，不填沿用字幕设置"},
                    },
                    "required": ["text", "start", "end"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "set_background",
                "description": "设置抠像后的背景。渐变或纯色。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "gradient_top": {"type": "string", "description": "渐变顶部色 如 12082b"},
                        "gradient_bottom": {"type": "string", "description": "渐变底部色 如 2d1b4e"},
                        "solid": {"type": "string", "description": "纯色（与渐变二选一）"},
                    },
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "set_canvas",
                "description": "设置画幅：9:16竖屏 / 16:9横屏 / 1:1方形 / 3:4竖版。",
                "parameters": {
                    "type": "object",
                    "properties": {"ratio": {"type": "string", "enum": ["9:16", "16:9", "1:1", "3:4"]}},
                    "required": ["ratio"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "set_bgm",
                "description": "设置背景音乐及音量。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string"},
                        "volume": {"type": "number", "description": "0~1，默认0.18"},
                    },
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "auto_subtitle_from",
                "description": "对某个音视频做语音识别，自动生成字幕并按时间铺到时间线。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "含人声的音频/视频"},
                        "language": {"type": "string", "description": "如 zh / en，默认自动"},
                    },
                    "required": ["path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_status",
                "description": "查看当前时间线状态：几个镜头、多长、画幅、BGM。",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "list_media",
                "description": "列出素材库里可用的素材文件名。",
                "parameters": {"type": "object", "properties": {}},
            },
        },
        {
            "type": "function",
            "function": {
                "name": "render",
                "description": "按当前时间线渲染导出 MP4。剪辑完成后必须调用它出片。",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "output": {"type": "string", "description": "输出文件名，默认 output.mp4"},
                    },
                    "required": [],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "clear",
                "description": "清空当前时间线，重新开始。",
                "parameters": {"type": "object", "properties": {}},
            },
        },
    ]

    # ---- 实现 ----
    def _add_clip(args):
        path = session.resolve(args["path"])
        info = ff.probe(path)
        if not info["has_video"]:
            return _err("该文件没有视频轨")
        mat = VideoMaterial(id=new_id(), path=path, duration_us=info["duration_us"],
                            width=info["width"], height=info["height"],
                            has_audio=info["has_audio"])
        session.tl.add_material(mat)
        speed = float(args.get("speed", 1.0)) or 1.0
        s0 = us(args.get("start", 0))
        dur_s = args.get("duration")
        src_dur = us(dur_s) if dur_s else (mat.duration_us - s0)
        src_dur = max(1, min(src_dur, mat.duration_us - s0))
        target_dur = int(src_dur / speed)
        chroma = None
        if args.get("chroma", False):
            chroma = ChromaKey(enabled=True, color="auto", similarity=0.15,
                               blend=0.08, despill=0.5, autoframe=True, fill_ratio=0.78)
        seg = Segment(material_id=mat.id, target=TimeRange(session.cursor, target_dur),
                      source=TimeRange(s0, src_dur), speed=speed, chroma=chroma,
                      fade_in=0.0, fade_out=0.0)
        session.vt.add(seg)
        if args.get("subtitle"):
            _text(args["subtitle"], session.cursor, session.cursor + target_dur, None, None)
        session.cursor += target_dur
        return _ok(f"已添加 {os.path.basename(path)}，当前总时长 {session.cursor/1e6:.1f}s")

    def _text(text, start_us, end_us, color, size_ratio):
        shared = dict(session.subtitle_style)
        if color is not None:
            shared['color'] = color
        if size_ratio is not None:
            shared['font_size_ratio'] = size_ratio
        shared = sub.normalize_style(shared)
        sz = shared['font_size_ratio']
        st = TextStyle(font_size=int(session.tl.height * sz / 100 * 8),
                       color=shared['color'], bold=shared['bold'],
                       stroke_width=0.08, stroke_color=shared['outline_color'],
                       has_shadow=shared['shadow']>0, pos_y=shared['position_y_ratio'],
                       subtitle_style=shared)
        mat = TextMaterial(id=new_id(), text=text, style=st)
        session.tl.add_material(mat)
        session.tt.add(Segment(material_id=mat.id,
                               target=TimeRange(int(start_us), int(end_us - start_us)),
                               text=text, text_style=st))

    def _add_subtitle(args):
        _text(args["text"], us(args["start"]), us(args["end"]),
              args.get("color"), args.get("size"))
        return _ok(f"已加字幕：{args['text']}")

    def _set_background(args):
        if args.get("solid"):
            session.tl.bg_gradient = None
            session.tl.bg_color = args["solid"]
        else:
            top = args.get("gradient_top", "12082b")
            bot = args.get("gradient_bottom", "2d1b4e")
            session.tl.bg_gradient = (top, bot)
            session.tl.bg_color = None
        return _ok("背景已设置")

    def _set_canvas(args):
        m = {"9:16": (1080, 1920), "16:9": (1920, 1080),
             "1:1": (1080, 1080), "3:4": (1080, 1440)}
        w, h = m.get(args["ratio"], (1080, 1920))
        session.tl.width, session.tl.height = w, h
        session.tl.canvas_ratio = args["ratio"]
        return _ok(f"画幅设为 {args['ratio']} ({w}x{h})")

    def _set_bgm(args):
        session.bgm = session.resolve(args["path"])
        session.bgm_volume = float(args.get("volume", 0.18))
        return _ok(f"BGM: {os.path.basename(session.bgm)}")

    def _auto_sub(args):
        from . import transcribe as tr
        from .subtitle import map_cues
        path = session.resolve(args["path"])
        segments = [s for s in session.vt.segments
                    if os.path.abspath(session.tl.materials[s.material_id].path) == os.path.abspath(path)]
        if not segments:
            return _err("先将该素材 add_clip 到时间线，字幕才能跟随剪辑位置")
        opts = session.subtitle_options
        cues = tr.transcribe(path, model_size=opts.get('model') or 'small', language=args.get('language', opts.get('language')),
                            initial_prompt=opts.get('glossary') or None, corrections=opts.get('corrections') or '',
                            cache_dir=os.path.join(os.path.dirname(__file__), "..", "app", "data", "asr-cache"))
        review = None
        if session.dialogue_book:
            from .dialogue import correct_cues
            from .drama import parse_filename
            parsed = parse_filename(os.path.basename(path))
            book = session.dialogue_book
            lines = book['episodes'].get(str(parsed[0]) if parsed else '', book['episodes'].get('*', []))
            if not lines and not parsed:
                raise ValueError('此素材无法判断集数，请使用带集数的文件名，或导入不含集数标题的单集台词本')
            original = [{'start_us': c.start_us, 'end_us': c.end_us, 'text': c.text} for c in cues]
            cues, review = correct_cues(cues, lines)
            if not lines:
                review['message'] = '台词本未覆盖本集，保留识别原文，请复核'
            session.dialogue_reviews.append({'path': path, 'book_name': book['name'],
                                            'original_cues': original, **review})
        count = 0
        for seg in segments:
            mat = session.tl.materials[seg.material_id]
            source = seg.effective_source(mat.duration_us)
            mapped = map_cues(cues, source_start_us=source.start, source_duration_us=source.duration,
                              timeline_start_us=seg.target.start, speed=seg.speed)
            for c in mapped:
                _text(c.text, c.start_us, c.end_us, None, None)
            count += len(mapped)
        return json.dumps({'ok': True, 'message': f"已按剪辑位置同步 {count} 条字幕" + ('；' + review['message'] if review else ''),
                           'dialogue_review': review}, ensure_ascii=False)

    def _status(args):
        return json.dumps(session.summary(), ensure_ascii=False)

    def _list_media(args):
        if not session.media_dir or not os.path.isdir(session.media_dir):
            return _ok("未设置素材库")
        files = [f for f in sorted(os.listdir(session.media_dir))
                 if f.lower().endswith((".mp4", ".mov", ".mkv", ".avi", ".webm", ".mp3", ".wav", ".jpg", ".png"))]
        return _ok("素材库: " + ", ".join(files))

    def _render(args):
        if not session.vt.segments:
            return _err("时间线是空的，先 add_clip")
        out = args.get("output", "output.mp4")
        output_dir = os.path.abspath(session.output_dir or os.path.join(os.path.dirname(__file__), "..", "test_out"))
        os.makedirs(output_dir, exist_ok=True)
        out = os.path.join(output_dir, os.path.basename(out.replace("\\", "/")))
        if not out.lower().endswith(".mp4"):
            return _err("输出文件应为 MP4")
        if os.path.exists(out):
            base, ext = os.path.splitext(out)
            out = base + "_" + new_id()[:8] + ext
        compose.compose(session.tl, out, bgm_path=session.bgm,
                        bgm_volume=session.bgm_volume)
        return json.dumps({'ok': True, 'message': f'已导出: {out}', 'video_path': out}, ensure_ascii=False)

    def _clear(args):
        directory = session.media_dir
        output_dir = session.output_dir
        subtitle_style = dict(session.subtitle_style)
        subtitle_options = dict(session.subtitle_options)
        dialogue_book = session.dialogue_book
        session.__init__(session.tl.width, session.tl.height, session.tl.fps)
        session.media_dir = directory
        session.output_dir = output_dir
        session.subtitle_style = subtitle_style
        session.subtitle_options = subtitle_options
        session.dialogue_book = dialogue_book
        return _ok("已清空")

    dispatch = {
        "add_clip": _add_clip, "add_subtitle": _add_subtitle,
        "set_background": _set_background, "set_canvas": _set_canvas,
        "set_bgm": _set_bgm, "auto_subtitle_from": _auto_sub,
        "get_status": _status, "list_media": _list_media,
        "render": _render, "clear": _clear,
    }
    return tools, dispatch


def _ok(msg):
    return json.dumps({"ok": True, "message": msg}, ensure_ascii=False)


def _err(msg):
    return json.dumps({"ok": False, "error": msg}, ensure_ascii=False)
