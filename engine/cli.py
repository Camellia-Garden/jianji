"""命令行入口 —— agent 通过它驱动剪辑。

用法:
  python -m engine.cli probe <媒体...>
  python -m engine.cli render --script job.json [--out out.mp4]
  python -m engine.cli subtitle <音视频> [--out subs.srt] [--model small]
  python -m engine.cli export-jianying --script job.json --draft-root DIR --name 草稿名
  python -m engine.cli doctor
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import ffmpeg_tools as ff
from . import script as sc
from . import render as rd
from . import subtitle as sub
from . import transcribe as tr
from . import jianying as jy


def _load(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def cmd_probe(args) -> int:
    for p in args.paths:
        try:
            info = ff.probe(p)
            print(json.dumps(info, ensure_ascii=False))
        except Exception as e:  # noqa: BLE001
            print(f"ERROR {p}: {e}", file=sys.stderr)
    return 0


def cmd_doctor(args) -> int:
    print("ffmpeg :", ff.ffmpeg_bin())
    print("ffprobe:", ff.ffprobe_bin())
    try:
        from faster_whisper import WhisperModel  # noqa: F401
        print("faster-whisper: OK")
    except Exception as e:  # noqa: BLE001
        print("faster-whisper: MISSING ->", e)
    try:
        import mcp  # noqa: F401
        print("mcp: OK")
    except Exception as e:  # noqa: BLE001
        print("mcp: MISSING ->", e)
    # 本地模型
    here = os.path.dirname(os.path.abspath(__file__))
    mdir = os.path.join(here, "models")
    if os.path.isdir(mdir):
        ms = [d for d in os.listdir(mdir) if os.path.isdir(os.path.join(mdir, d))]
        print("本地模型:", ms or "(空)")
    else:
        print("本地模型: (无 models 目录)")
    print("whisper model dir:", os.environ.get("JY_WHISPER_MODEL", "(未设置，使用已安装的本地模型)"))
    return 0


def cmd_subtitle(args) -> int:
    cues = tr.transcribe(
        args.media, model_size=args.model, language=args.language,
        device=args.device, compute_type=args.compute_type,
    )
    out = args.out or os.path.splitext(args.media)[0] + ".srt"
    sub.write_srt(cues, out)
    print(f"字幕已写入 {out}（{len(cues)} 条）")
    return 0


def cmd_render(args) -> int:
    spec = _load(args.script)
    tl = sc.build_timeline(spec)

    # 若声明了自动字幕
    asr = spec.get("subtitles")
    if asr:
        src = asr.get("from") if isinstance(asr, dict) else asr
        cues = tr.transcribe(
            src, model_size=asr.get("model", "small") if isinstance(asr, dict) else "small",
            language=asr.get("language") if isinstance(asr, dict) else None,
        )
        # 字幕段加入文字轨
        from .model import Segment, TimeRange, TextMaterial, TextStyle, new_id
        tt = next((t for t in tl.tracks if t.type == "text"), None) or tl.add_track("text")
        style = TextStyle(font_size=8)
        for c in cues:
            mat = TextMaterial(id=new_id(), text=c.text, style=style)
            tl.add_material(mat)
            seg = Segment(
                material_id=mat.id,
                target=TimeRange(c.start_us, c.end_us - c.start_us),
                text=c.text, text_style=style,
            )
            tt.add(seg)

    out = args.out or spec.get("output", "out.mp4")
    ass_path = None
    if spec.get("ass"):
        ass_path = spec["ass"]
    rd.render(
        tl, out,
        bgm_path=spec.get("bgm"),
        bgm_volume=float(spec.get("bgm_volume", 0.25)),
        burn_subtitles=not spec.get("no_subtitle", False),
        ass_path=ass_path,
        crf=int(spec.get("crf", 20)),
        preset=spec.get("preset", "medium"),
    )
    print(f"已渲染 {out}  ({tl.total_duration()/1e6:.2f}s, {tl.width}x{tl.height})")
    return 0


def cmd_export(args) -> int:
    spec = _load(args.script)
    tl = sc.build_timeline(spec)
    d = jy.export(tl, args.draft_root, args.name)
    print(f"剪映草稿已导出: {d}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="engine", description="剪映式自动剪辑引擎")
    subp = ap.add_subparsers(dest="cmd", required=True)

    p = subp.add_parser("probe", help="探测媒体信息")
    p.add_argument("paths", nargs="+")
    p.set_defaults(func=cmd_probe)

    p = subp.add_parser("doctor", help="自检环境")
    p.set_defaults(func=cmd_doctor)

    p = subp.add_parser("subtitle", help="语音识别生成 SRT")
    p.add_argument("media")
    p.add_argument("--out")
    p.add_argument("--model", default="tiny")
    p.add_argument("--language", default=None)
    p.add_argument("--device", default="cpu")
    p.add_argument("--compute-type", default="int8")
    p.set_defaults(func=cmd_subtitle)

    p = subp.add_parser("render", help="渲染时间线")
    p.add_argument("--script", required=True)
    p.add_argument("--out")
    p.set_defaults(func=cmd_render)

    p = subp.add_parser("export-jianying", help="导出剪映草稿工程")
    p.add_argument("--script", required=True)
    p.add_argument("--draft-root", required=True)
    p.add_argument("--name", required=True)
    p.set_defaults(func=cmd_export)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
