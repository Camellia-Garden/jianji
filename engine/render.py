"""时间线渲染：用 ffmpeg 把 Timeline 渲染为 mp4。

第一版聚焦 agent 最常用的「顺序多片段 → 统一画幅 → 变速 → 烧字幕 → 混 BGM」流水线，
不做复杂多层叠加（视频层只取主视频轨顺序拼接；文字轨作为字幕烧录）。
"""
from __future__ import annotations

import os
import tempfile

from . import ffmpeg_tools as ff
from .model import Timeline, Segment, VideoMaterial, TextMaterial
from . import subtitle as sub


def _atempo_chain(speed: float) -> str:
    """把任意速度拆成 0.5~2.0 的 atempo 链。"""
    if abs(speed - 1.0) < 1e-3:
        return ""
    parts = []
    s = speed
    while s > 2.0:
        parts.append("atempo=2.0")
        s /= 2.0
    while s < 0.5:
        parts.append("atempo=0.5")
        s /= 0.5
    parts.append(f"atempo={s:.6f}")
    return "," + ",".join(parts)


def _video_segments(tl: Timeline) -> list[tuple[str, Segment, VideoMaterial]]:
    out = []
    for t in tl.tracks:
        if t.type != "video":
            continue
        for seg in t.segments:
            mat = tl.materials.get(seg.material_id)
            if isinstance(mat, VideoMaterial):
                out.append((mat.path, seg, mat))
    out.sort(key=lambda x: x[1].target.start)
    return out


def _text_cues(tl: Timeline) -> list[sub.Cue]:
    cues = []
    for t in tl.tracks:
        if t.type != "text":
            continue
        for seg in t.segments:
            if seg.text:
                cues.append(sub.Cue(seg.target.start, seg.target.end, seg.text))
    cues.sort(key=lambda c: c.start_us)
    return cues


def render(
    tl: Timeline,
    out_path: str,
    *,
    bgm_path: str | None = None,
    bgm_volume: float = 0.25,
    burn_subtitles: bool = True,
    ass_path: str | None = None,
    crf: int = 20,
    preset: str = "medium",
    progress: bool = True,
) -> str:
    W, H, FPS = tl.width, tl.height, tl.fps
    vsegs = _video_segments(tl)
    if not vsegs:
        raise ValueError("时间线没有视频片段，无法渲染")

    tmpdir = tempfile.mkdtemp(prefix="jyrender_")
    inputs: list[str] = []
    filter_parts: list[str] = []
    vlabels, alabels = [], []

    for idx, (path, seg, mat) in enumerate(vsegs):
        inputs += ["-i", path]
        src = seg.effective_source(mat.duration_us)
        ss = src.start / 1_000_000
        ee = src.end / 1_000_000
        spd = seg.speed if seg.speed > 0 else 1.0
        vf = (
            f"[{idx}:v]fps={FPS},trim=start={ss:.6f}:end={ee:.6f},"
            f"setpts=(PTS-STARTPTS)/{spd:.6f},"
            f"scale={W}:{H}:force_original_aspect_ratio=decrease,"
            f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1[v{idx}]"
        )
        filter_parts.append(vf)
        vlabels.append(f"[v{idx}]")

        if mat.has_audio:
            af = (
                f"[{idx}:a]atrim=start={ss:.6f}:end={ee:.6f},asetpts=PTS-STARTPTS"
                f"{_atempo_chain(spd)},"
                f"aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
                f"volume={seg.volume:.3f}[a{idx}]"
            )
        else:
            # 无音轨：生成等长静音，保证 concat 的音频段数对齐
            dur = seg.target.duration / 1_000_000
            filter_parts.append(
                f"anullsrc=r=44100:cl=stereo,atrim=duration={dur:.6f},"
                f"aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[a{idx}]"
            )
            alabels.append(f"[a{idx}]")
            continue
        filter_parts.append(af)
        alabels.append(f"[a{idx}]")

    n = len(vsegs)
    filter_parts.append("".join(vlabels) + f"concat=n={n}:v=1:a=0[vcat]")

    vfinal = "[vcat]"
    if burn_subtitles:
        cues = _text_cues(tl)
        if ass_path is None:
            ass_path = os.path.join(tmpdir, "subs.ass")
        if cues and ass_path:
            sub.write_ass(cues, ass_path, width=W, height=H)
            filter_parts.append(f"[vcat]{sub.burn_filter(ass_path)}[vsub]")
            vfinal = "[vsub]"

    # 音频拼接
    filter_parts.append("".join(alabels) + f"concat=n={n}:v=0:a=1[acat]")
    afinal = "[acat]"
    extra_inputs = []
    if bgm_path:
        bgm_idx = len(inputs) // 2  # 输入序号（每个 -i 占 2）
        extra_inputs += ["-i", bgm_path]
        total = tl.total_duration() / 1_000_000
        filter_parts.append(
            f"[{bgm_idx}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
            f"volume={bgm_volume:.3f},atrim=duration={total:.6f},asetpts=PTS-STARTPTS[bgm]"
        )
        filter_parts.append("[acat][bgm]amix=inputs=2:duration=first:dropout_transition=0[amix]")
        afinal = "[amix]"

    filter_complex = ";".join(filter_parts)

    args = [
        ff.ffmpeg_bin(), "-y",
        *inputs, *extra_inputs,
        "-filter_complex", filter_complex,
        "-map", vfinal, "-map", afinal,
        "-c:v", "libx264", "-crf", str(crf), "-preset", preset, "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100",
        "-movflags", "+faststart",
        out_path,
    ]
    ff.run(args)
    return out_path
