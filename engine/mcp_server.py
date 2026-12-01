"""MCP 服务：把剪辑引擎暴露为 agent 可调用的工具（stdio 传输）。

启动:
  python -m engine.mcp_server

在 agent 客户端（Claude Desktop / Cursor / 本应用等）的 MCP 配置里登记为 stdio 服务即可。
依赖: pip install mcp
工具:
  probe_media(path)
  render_video(spec_json)          # spec 见 engine/script.py 文档
  transcribe_to_srt(media, out?, model?)
  export_jianying(spec_json, draft_root, name)
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine import ffmpeg_tools as ff
from engine import script as sc
from engine import render as rd
from engine import transcribe as tr
from engine import subtitle as sub
from engine import jianying as jy

try:
    from mcp.server.fastmcp import FastMCP
except Exception as e:  # noqa: BLE001
    sys.stderr.write(f"缺少 mcp 包: {e}\n请 pip install mcp\n")
    raise

mcp = FastMCP("jianying-auto-editor")


@mcp.tool()
def probe_media(path: str) -> str:
    """探测媒体文件信息（时长/分辨率/是否有音视频）。"""
    return json.dumps(ff.probe(path), ensure_ascii=False)


@mcp.tool()
def render_video(spec_json: str) -> str:
    """按剪辑脚本 JSON 渲染视频。

    spec 示例:
    {"output":"out.mp4","width":1080,"height":1920,"fps":30,
     "clips":[{"path":"a.mp4","start":0,"end":3,"speed":1.2}],
     "texts":[{"text":"标题","start":0,"end":3,"font_size":8}],
     "subtitles":{"from":"narration.mp4","model":"tiny","language":"zh"},
     "bgm":"music.mp3","bgm_volume":0.2}
    """
    spec = json.loads(spec_json)
    tl = sc.build_timeline(spec)
    asr = spec.get("subtitles")
    if asr:
        src = asr.get("from") if isinstance(asr, dict) else asr
        cues = tr.transcribe(
            src,
            model_size=(asr.get("model", "tiny") if isinstance(asr, dict) else "tiny"),
            language=(asr.get("language") if isinstance(asr, dict) else None),
        )
        from engine.model import Segment, TimeRange, TextMaterial, TextStyle, new_id
        tt = next((t for t in tl.tracks if t.type == "text"), None) or tl.add_track("text")
        style = TextStyle(font_size=8)
        for c in cues:
            mat = TextMaterial(id=new_id(), text=c.text, style=style)
            tl.add_material(mat)
            tt.add(Segment(material_id=mat.id,
                           target=TimeRange(c.start_us, c.end_us - c.start_us),
                           text=c.text, text_style=style))
    out = spec.get("output", "out.mp4")
    rd.render(tl, out, bgm_path=spec.get("bgm"),
              bgm_volume=float(spec.get("bgm_volume", 0.25)),
              burn_subtitles=not spec.get("no_subtitle", False),
              crf=int(spec.get("crf", 20)))
    return f"已渲染 {out} ({tl.total_duration()/1e6:.2f}s)"


@mcp.tool()
def transcribe_to_srt(media: str, out: str = "", model: str = "tiny", language: str = "") -> str:
    """对音视频做语音识别，生成 SRT 字幕文件。language 留空自动检测。"""
    cues = tr.transcribe(media, model_size=model, language=language or None)
    dst = out or os.path.splitext(media)[0] + ".srt"
    sub.write_srt(cues, dst)
    return f"字幕已写入 {dst} ({len(cues)} 条)"


@mcp.tool()
def export_jianying(spec_json: str, draft_root: str, name: str) -> str:
    """按剪辑脚本导出为剪映草稿工程（可在剪映中打开精修）。"""
    spec = json.loads(spec_json)
    tl = sc.build_timeline(spec)
    d = jy.export(tl, draft_root, name)
    return f"剪映草稿已导出: {d}"


if __name__ == "__main__":
    mcp.run()
