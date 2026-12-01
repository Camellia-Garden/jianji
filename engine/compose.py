"""分层合成渲染器：绿幕抠像 + 渐变背景 + 自动取景 + 字幕，对标剪映的基础合成能力。

与 render.py 的区别：
  render.py  —— 顺序拼接为主（简单场景）
  compose.py —— 每一段独立做「背景 + 抠像人物」合成，再拼接（绿幕素材场景）

核心技术点（实测有效）：
  1. chromakey 抠绿 + despill 去绿边
  2. alphaextract+bbox 自动探测人物包围盒，crop 后缩放到画布固定占比
  3. geq 生成垂直/对角渐变背景（老版 ffmpeg 无 gradients 滤镜）
  4. overlay 把人物贴到背景上
  5. ASS 字幕烧录（大字梗图风、描边、底框）
"""
from __future__ import annotations

import os
import tempfile

from . import ffmpeg_tools as ff
from . import autoframe as af
from . import subtitle as sub
from . import transition as tr
from .model import Timeline, Segment, VideoMaterial, TextMaterial, ChromaKey


def _gradient_source(w: int, h: int, dur: float, top: str, bottom: str,
                     angle: str = "v") -> str:
    """生成渐变背景的 lavfi 源字符串。颜色为 RRGGBB 十六进制。"""
    def rgb(c):
        c = c.lstrip("#").lstrip("0x")
        return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    r1, g1, b1 = rgb(top)
    r2, g2, b2 = rgb(bottom)
    if angle == "d":  # 对角
        rf = f"({r1}+({r2}-{r1})*(X/W+Y/H)/2)"
        gf = f"({g1}+({g2}-{g1})*(X/W+Y/H)/2)"
        bf = f"({b1}+({b2}-{b1})*(X/W+Y/H)/2)"
    else:  # 垂直
        rf = f"({r1}+({r2}-{r1})*Y/H)"
        gf = f"({g1}+({g2}-{g1})*Y/H)"
        bf = f"({b1}+({b2}-{b1})*Y/H)"
    return f"color=c=black:s={w}x{h}:d={dur:.3f},geq=r='{rf}':g='{gf}':b='{bf}'"


def _seg_video_filter(idx: int, seg: Segment, mat: VideoMaterial,
                      timeline: Timeline, src_range, speed: float,
                      chroma: ChromaKey) -> str:
    """单段的视频处理链，输出 [vseg{idx}]（已合成背景）。"""
    ss, ee = src_range
    W, H, fps = timeline.width, timeline.height, timeline.fps
    ck = chroma
    parts = []

    # 1. 抠像（若启用）
    fg_chain = f"[{idx}:v]fps={fps},trim=start={ss:.6f}:end={ee:.6f},setpts=(PTS-STARTPTS)/{speed:.6f}"
    # 用户旋转/镜像（在抠像前做，避免坐标错位）
    tf = seg.transform
    if tf:
        if tf.flip_h:
            fg_chain += ",hflip"
        if tf.flip_v:
            fg_chain += ",vflip"
        if tf.rotation:
            fg_chain += f",rotate={tf.rotation}*PI/180:ow=rotw(iw):oh=roth(ih):c=none"
        # 亮度/透明度
        if tf.alpha < 1.0:
            fg_chain += f",format=rgba,colorchannelmixer=aa={tf.alpha:.3f}"
    if ck and ck.enabled:
        # 自动检测绿幕色（若用户没显式指定非常规值）
        key_color = ck.color
        if key_color in ("auto", "0x00FF00", "0x00ff00", ""):
            detected = af.detect_green_color(mat.path)
            if detected:
                key_color = detected
        fg_chain += f",chromakey={key_color}:{ck.similarity}:{ck.blend}"
        if ck.despill > 0:
            fg_chain += f",despill=type=green:mix={ck.despill}"
        # 自动取景：crop 到人物包围盒再缩放
        if ck.autoframe:
            bbox = af.detect_foreground_bbox(
                mat.path, chroma_color=key_color,
                similarity=ck.similarity, blend=ck.blend)
            if bbox:
                cw, ch = bbox["w"], bbox["h"]
                # 放宽边距，吃掉抠像边缘残留
                padw = int(cw * 0.05)
                padh = int(ch * 0.05)
                cx = max(0, bbox["x"] - padw)
                cy = max(0, bbox["y"] - padh)
                cw = min(bbox["src_w"] - cx, cw + 2 * padw)
                ch = min(bbox["src_h"] - cy, ch + 2 * padh)
                fg_chain += f",crop={cw}:{ch}:{cx}:{cy}"
                # 缩放：高度占 fill_ratio，但不能超宽/超高
                target_h = int(H * ck.fill_ratio)
                if cw > 0:
                    # 若按高度缩放后宽度超出画布，则改按宽度缩放
                    w_at = cw * target_h / ch
                    if w_at > W:
                        target_h = int(W * ch / cw)
                target_h = max(64, min(target_h, H))
                fg_chain += f",scale=-2:{target_h}"
                # 兜底：超出画布则居中裁切
                fg_chain += f",crop=min(iw\\,{W}):min(ih\\,{H}):(iw-min(iw\\,{W}))/2:(ih-min(ih\\,{H}))/2"
                fg_chain += ",format=rgba"
                fg_chain += f"[fg{idx}]"
                parts.append(fg_chain)

                # 2. 背景
                bg_src = _bg_source(timeline, (ee - ss) / speed)
                parts.append(f"{bg_src}[bg{idx}]")
                ypos = "H-h" if ck.align_bottom else "(H-h)/2"
                parts.append(
                    f"[bg{idx}][fg{idx}]overlay=(W-w)/2:{ypos}:shortest=1:format=auto[vseg{idx}]")
                return ";".join(parts)
        # 未取景成功：直接在原图整幅上抠像后缩放（保持 alpha）
        fg_chain += (f",scale={W * 2}:-2:force_original_aspect_ratio=decrease,"
                     f"format=rgba,"
                     f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black@0,"
                     f"crop={W}:{H},setsar=1[fg{idx}]")
        parts.append(fg_chain)
        bg_src = _bg_source(timeline, (ee - ss) / speed)
        parts.append(f"{bg_src}[bg{idx}]")
        parts.append(f"[bg{idx}][fg{idx}]overlay=0:0:shortest=1[vseg{idx}]")
        return ";".join(parts)

    # 无抠像：常规缩放补边
    fg_chain += (f",scale={W}:{H}:force_original_aspect_ratio=decrease,"
                 f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1[vseg{idx}]")
    return fg_chain


def _bg_source(timeline: Timeline, dur: float) -> str:
    """根据当前背景设置生成 lavfi 源（统一转 rgba，保证 overlay 正确合成）。"""
    W, H = timeline.width, timeline.height
    if timeline.bg_gradient:
        top, bottom = timeline.bg_gradient
        src = _gradient_source(W, H, dur, top, bottom)
    else:
        src = f"color=c={timeline.bg_color or 'black'}:s={W}x{H}:d={dur:.3f}"
    return src + ",format=rgba"


def _atempo_chain(speed: float) -> str:
    if abs(speed - 1.0) < 1e-3:
        return ""
    parts = []
    s = speed
    while s > 2.0:
        parts.append("atempo=2.0"); s /= 2.0
    while s < 0.5:
        parts.append("atempo=0.5"); s /= 0.5
    parts.append(f"atempo={s:.6f}")
    return "," + ",".join(parts)


def compose(
    tl: Timeline,
    out_path: str,
    *,
    burn_subtitles: bool = True,
    bgm_path: str | None = None,
    bgm_volume: float = 0.25,
    crf: int = 20,
    preset: str = "medium",
    default_volume: float = 1.0,
) -> str:
    W, H, FPS = tl.width, tl.height, tl.fps

    # 收集视频段
    vsegs = []
    for t in tl.tracks:
        if t.type != "video":
            continue
        for seg in t.segments:
            mat = tl.materials.get(seg.material_id)
            if isinstance(mat, VideoMaterial):
                vsegs.append((seg, mat))
    vsegs.sort(key=lambda x: x[0].target.start)
    if not vsegs:
        raise ValueError("时间线没有视频片段")

    inputs: list[str] = []
    fparts: list[str] = []
    vlabels: list[str] = []
    alabels: list[str] = []

    for idx, (seg, mat) in enumerate(vsegs):
        inputs += ["-i", mat.path]
        src = seg.effective_source(mat.duration_us)
        ss, ee = src.start / 1e6, src.end / 1e6
        speed = seg.speed if seg.speed > 0 else 1.0
        chroma = seg.chroma or ChromaKey(enabled=False)

        seg_dur = seg.target.duration / 1e6
        fparts.append(_seg_video_filter(idx, seg, mat, tl, (ss, ee), speed, chroma))

        # 段内淡入淡出（转场效果）
        fade_in = getattr(seg, "fade_in", 0.0) or 0.0
        fade_out = getattr(seg, "fade_out", 0.0) or 0.0
        fv = tr.seg_fade_filter(fade_in, fade_out, seg_dur)
        if fv:
            fparts.append(f"[vseg{idx}]{fv}[vsegf{idx}]")
            vlabels.append(f"[vsegf{idx}]")
        else:
            vlabels.append(f"[vseg{idx}]")

        # 音频
        af_fade = tr.seg_audio_fade_filter(fade_in, fade_out, seg_dur)
        if mat.has_audio:
            vol = seg.volume if seg.volume is not None else default_volume
            chain = (f"[{idx}:a]atrim=start={ss:.6f}:end={ee:.6f},asetpts=PTS-STARTPTS"
                     f"{_atempo_chain(speed)},"
                     f"aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
                     f"volume={vol:.3f}")
            if af_fade:
                chain += "," + af_fade
            fparts.append(chain + f"[a{idx}]")
        else:
            fparts.append(
                f"anullsrc=r=44100:cl=stereo,atrim=duration={seg_dur:.6f},"
                f"aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[a{idx}]"
            )
        alabels.append(f"[a{idx}]")

    n = len(vsegs)
    fparts.append("".join(vlabels) + f"concat=n={n}:v=1:a=0[vcat]")
    fparts.append("".join(alabels) + f"concat=n={n}:v=0:a=1[acat]")
    vfinal, afinal = "[vcat]", "[acat]"

    # 字幕
    if burn_subtitles:
        cues = []
        for t in tl.tracks:
            if t.type != "text":
                continue
            for seg in t.segments:
                if seg.text:
                    cues.append((seg.target.start, seg.target.end, seg.text, seg.text_style))
        if cues:
            cues.sort(key=lambda c: c[0])
            tmpdir = tempfile.mkdtemp(prefix="jyc_")
            ass_path = os.path.join(tmpdir, "subs.ass")
            _write_ass_rich(cues, ass_path, W, H)
            fparts.append(f"[vcat]{sub.burn_filter(ass_path)}[vsub]")
            vfinal = "[vsub]"

    # BGM
    if bgm_path:
        bgm_idx = len(inputs) // 2
        inputs += ["-i", bgm_path]
        total = sum(s.target.duration for s, _ in vsegs) / 1e6
        fparts.append(
            f"[{bgm_idx}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
            f"volume={bgm_volume:.3f},atrim=duration={total:.6f},asetpts=PTS-STARTPTS[bgm]"
        )
        fparts.append("[acat][bgm]amix=inputs=2:duration=first:dropout_transition=0[amix]")
        afinal = "[amix]"

    fc = ";".join(fparts)
    args = [
        ff.ffmpeg_bin(), "-y", *inputs,
        "-filter_complex", fc,
        "-map", vfinal, "-map", afinal,
        "-c:v", "libx264", "-crf", str(crf), "-preset", preset, "-pix_fmt", "yuv420p",
        "-r", str(FPS),  # 输出编码时统一帧率，兼容已移除 -vsync 的 FFmpeg 版本。
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100",
        "-movflags", "+faststart", out_path,
    ]
    ff.run(args)
    return out_path


def _write_ass_rich(cues, path, W, H):
    """梗图风字幕：大字、粗描边、可选底框。"""
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
"""
    styles = []
    events = []
    for (start, end, text, style) in cues:
        text = sub.clean_text(text)
        if not text:
            continue
        st = style
        if st and st.subtitle_style is not None:
            shared = sub.normalize_style(st.subtitle_style)
            sname = f"S{len(styles)}"
            styles.append(sub.ass_style_line(sname, H, shared))
            t = r'{\q2}' + sub.ass_text(text, W, H, shared['position_x_ratio'], shared['position_y_ratio'])
            events.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},{sname},,0,0,0,,{t}")
            continue
        # 梗图风：字号占画布高度 7%，粗描边，下方 1/5 处
        fsize = int(H * 0.072)
        color = _ass_color((st.color if st else "#ffe066"))
        out_color = _ass_color((st.stroke_color if st else "#000000"))
        bold = -1 if (st is None or st.bold) else 0
        outline = max(4, int(H * 0.005))
        # 底框：BorderStyle=3 时 Outline 是框的留白（不能太大）
        use_box = bool(st and st.box)
        if use_box:
            bstyle = 3
            outline = max(6, int(fsize * 0.12))
            back = _ass_color((st.box_color or "#000000"), 90)
        else:
            bstyle = 1
            back = "&H00000000"
        shadow = 0
        # 垂直位置：默认底部 24% 处
        pos_y = st.pos_y if (st and st.pos_y is not None) else 0.76
        margin_v = int(H * (1.0 - pos_y))
        sname = f"S{len(styles)}"
        styles.append(
            f"Style: {sname},Microsoft YaHei,{fsize},{color},{color},{out_color},{back},"
            f"{bold},0,0,0,100,100,0,0,{bstyle},{outline},{shadow},2,50,50,{margin_v},1"
        )
        t = sub.ass_text(text, W, H)
        events.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},{sname},,0,0,0,,{t}")
    with open(path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(styles) + "\n\n[Events]\n"
                "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                + "\n".join(events) + "\n")


def _ass_color(hex_color: str, alpha: int = 0) -> str:
    h = hex_color.strip()
    if h.startswith("#"):
        h = h[1:]
    elif h.lower().startswith("0x"):
        h = h[2:]
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        h = "ffffff"
    try:
        int(h, 16)
    except ValueError:
        h = "ffffff"
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def _ts(us: int) -> str:
    cs = us // 10_000
    h, cs = divmod(cs, 360_000)
    m, cs = divmod(cs, 6_000)
    s, cs = divmod(cs, 100)
    return f"{h:d}:{m:02d}:{s:02d}.{cs:02d}"
