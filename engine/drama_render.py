"""逐镜头规范化、按集拼接、字幕校正后导出。"""
from __future__ import annotations
from dataclasses import asdict
from pathlib import Path
import hashlib
import json
import math
import subprocess
import tempfile
import time
import uuid
from . import ffmpeg_tools as ff, subtitle as sub, transcribe as tr
from .drama import fingerprint
from .dialogue import correct_cues, ALIGNMENT_VERSION


class Cancelled(Exception):
    pass


def save_json(path: Path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)


def run_ffmpeg(args, check_cancel=lambda: None):
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen([str(x) for x in args], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=log,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        started = time.monotonic()
        try:
            while proc.poll() is None:
                check_cancel()
                if time.monotonic() - started > 21600:
                    raise TimeoutError("单次渲染超过六小时")
                time.sleep(0.15)
            if proc.returncode:
                log.seek(0, 2)
                log.seek(max(0, log.tell() - 4000))
                raise RuntimeError(log.read().decode("utf-8", errors="replace"))
        finally:
            if proc.poll() is None:
                proc.terminate()
                try: proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
    check_cancel()


def choose_bgm(directory: str, mood: str = "") -> str | None:
    if not directory:
        return None
    root = Path(directory).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("BGM 路径应为文件夹")
    files = sorted(p for p in root.iterdir() if p.is_file()
                   and p.suffix.lower() in {".mp3", ".wav", ".m4a", ".flac", ".ogg"}
                   and p.resolve().is_relative_to(root))
    if not files:
        raise ValueError("BGM 文件夹内没有支持的音频")
    moods = {"紧张": ["悬疑", "紧张", "tension", "suspense"], "温柔": ["温柔", "温馨", "piano", "calm"],
             "欢乐": ["欢乐", "搞笑", "轻快", "happy", "fun"], "悲伤": ["悲伤", "伤感", "sad"]}
    keywords = moods.get(mood, [mood] if mood else [])
    return str(max(files, key=lambda p: sum(k.casefold() in p.stem.casefold() for k in keywords)))


def prepare_episode(clips, folder: Path, options, cache_dir: Path, progress, check_cancel):
    folder.mkdir(parents=True, exist_ok=True)
    for clip in clips:
        actual = fingerprint(clip["path"])
        if any(actual[k] != clip[k] for k in ("size", "mtime_ns")):
            raise ValueError(f"素材在扫描后已变更，请重新扫描：{clip['name']}")
    prepare_options = {k: options.get(k) for k in ('model', 'language', 'subtitles', 'canvas', 'glossary', 'corrections', 'dialogue_lines', 'dialogue_book_name')}
    signature = hashlib.sha256(json.dumps(
        {"clips": clips, "options": prepare_options, "asr_version": tr.CACHE_VERSION,
         "alignment_version": ALIGNMENT_VERSION, "version": 2}, sort_keys=True).encode()).hexdigest()
    metadata = folder / "episode.json"
    if metadata.is_file() and (folder / "base.mkv").is_file():
        saved = json.loads(metadata.read_text(encoding="utf-8"))
        if saved.get("signature") == signature:
            progress({"stage": "cached", "message": "复用本集视频与字幕"})
            return saved
    first = ff.probe(clips[0]["path"])
    if not first["width"] or not first["height"]:
        raise ValueError("素材没有可用画面")
    width, height = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080),
                     "test": (320, 240)}.get(options.get("canvas", "source"),
                                           (first["width"], first["height"]))
    width, height = max(2, width // 2 * 2), max(2, height // 2 * 2)
    fps, cursor = 30, 0
    all_cues, timeline, files = [], [], []
    for index, clip in enumerate(clips):
        check_cancel()
        progress({"stage": "preparing", "clip": index + 1, "clips": len(clips),
                  "clip_name": clip['name'],
                  "message": f"镜头 {clip['shot']} · {clip['name']}"})
        info = ff.probe(clip["path"])
        if not info["has_video"] or info["duration_us"] <= 0:
            raise ValueError(f"视频无有效时长：{clip['name']}")
        frames = max(1, round(info["duration_us"] / 1e6 * fps))
        duration = frames / fps
        duration_us = round(duration * 1e6)
        cues = []
        if info["has_audio"] and options.get("subtitles", True):
            cues = tr.transcribe(clip["path"], model_size=options.get("model", "small"),
                                language=options.get("language", "zh"),
                                initial_prompt=options.get("glossary") or None,
                                corrections=options.get("corrections", ""),
                                cache_dir=cache_dir, progress=progress, check_cancel=check_cancel)
        all_cues += sub.map_cues(cues, source_start_us=0, source_duration_us=duration_us,
                                timeline_start_us=cursor)
        normalized = folder / f"clip-{index:05d}.mkv"
        marker = folder / f"clip-{index:05d}.json"
        clip_sig = {"source": fingerprint(clip["path"]), "width": width, "height": height, "frames": frames}
        cached = normalized.is_file() and marker.is_file()
        if cached:
            try: cached = json.loads(marker.read_text(encoding="utf-8")) == clip_sig
            except ValueError: cached = False
        if not cached:
            progress({"stage": "normalizing", "message": f"规范化镜头 {index + 1}/{len(clips)}"})
            temp = folder / f"clip-{index:05d}.partial.mkv"
            args = [ff.ffmpeg_bin(), "-y", "-i", clip["path"]]
            if not info["has_audio"]:
                args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
            vf = (f"fps={fps},scale={width}:{height}:force_original_aspect_ratio=decrease,"
                  f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
                  f"tpad=stop_mode=clone:stop_duration=1,trim=duration={duration:.9f},setpts=PTS-STARTPTS")
            args += ["-map", "0:v:0", "-map", "0:a:0" if info["has_audio"] else "1:a:0",
                     "-vf", vf, "-af", f"apad,atrim=duration={duration:.9f},asetpts=PTS-STARTPTS",
                     "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                     "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2",
                     "-t", f"{duration:.9f}", "-threads", "4", temp]
            run_ffmpeg(args, check_cancel)
            temp.replace(normalized)
            save_json(marker, clip_sig)
        files.append((normalized.name, duration))
        timeline.append({"shot": clip["shot"], "source": clip["path"], "name": clip["name"],
                         "start_us": cursor, "duration_us": duration_us, "has_audio": info["has_audio"]})
        cursor += duration_us
    original_cues = [asdict(c) for c in all_cues]
    dialogue_review = None
    if options.get('subtitles', True) and 'dialogue_lines' in options:
        check_cancel()
        progress({'stage': 'correcting', 'message': '对照本集台词本校正错字，保留语音时间轴'})
        all_cues, dialogue_review = correct_cues(all_cues, options['dialogue_lines'])
        dialogue_review['book_name'] = options.get('dialogue_book_name', '')
        if not options['dialogue_lines']:
            dialogue_review['message'] = '台词本未覆盖本集，已保留语音识别原文，请复核'
        progress({'stage': 'correcting', 'message': dialogue_review['message']})
    concat = folder / "concat.txt"
    concat.write_text("ffconcat version 1.0\n" + "".join(
        f"file '{name}'\nduration {duration:.9f}\n" for name, duration in files), encoding="utf-8")
    progress({"stage": "joining", "message": "拼接本集视频主轨"})
    temp_base = folder / "base.partial.mkv"
    # FFmpeg 4.2 Windows 的 concat 基目录解析要求正斜杠 URL。
    run_ffmpeg([ff.ffmpeg_bin(), "-y", "-f", "concat", "-safe", "1", "-i", concat.as_posix(),
                "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", temp_base], check_cancel)
    temp_base.replace(folder / "base.mkv")
    sub.validate_cues(all_cues, cursor)
    data = {"signature": signature, "width": width, "height": height, "fps": fps,
            "duration_us": cursor, "video_track": timeline, "cues": [asdict(c) for c in all_cues],
            "manual_revision": 0, "subtitles_enabled": options.get("subtitles", True),
            "original_cues": original_cues, "dialogue_review": dialogue_review,
            "subtitle_style": sub.normalize_style(options.get('subtitle_style'))}
    save_json(metadata, data)
    return data


def _rms(path, intervals, check_cancel):
    import numpy as np
    energy, count = 0.0, 0
    for start, duration in intervals:
        check_cancel()
        proc = subprocess.run(
            [ff.ffmpeg_bin(), "-v", "error", "-ss", str(start), "-t", str(duration),
             "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if proc.returncode:
            raise RuntimeError("无法测量音量：" + proc.stderr.decode("utf-8", errors="replace")[-500:])
        samples = np.frombuffer(proc.stdout, dtype="<f4")
        energy += float(np.dot(samples.astype("float64"), samples))
        count += len(samples)
    return math.sqrt(energy / max(count, 1))


def render_episode(folder: Path, number: int, options, progress, check_cancel):
    data = json.loads((folder / "episode.json").read_text(encoding="utf-8"))
    cues = [sub.Cue(**c) for c in data["cues"]]
    sub.validate_cues(cues, data["duration_us"])
    base, stem = folder / "base.mkv", f"第{number:03d}集"
    srt, ass, output = folder / f"{stem}.srt", folder / f"{stem}.ass", folder / f"{stem}.mp4"
    sub.write_srt(cues, str(srt))
    style = sub.normalize_style(data.get('subtitle_style', options.get('subtitle_style')))
    sub.write_ass(cues, str(ass), width=data["width"], height=data["height"], **style)
    save_json(folder / f"{stem}.timeline.json", {
        "canvas": {"width": data["width"], "height": data["height"], "fps": data["fps"]},
        "video_track": data["video_track"], "subtitle_track": [asdict(c) for c in sub.display_cues(cues)],
        "subtitle_style": style, "subtitle_text_format": "comma-space-no-punctuation"})
    bgm = choose_bgm(options.get("bgm_dir", ""), options.get("mood", ""))
    mix = None
    args = [ff.ffmpeg_bin(), "-y", "-i", base]
    if bgm:
        progress({"stage": "mixing", "message": "测量对白时段原声和 BGM 音量"})
        intervals = [(c.start_us / 1e6, min(2.0, (c.end_us - c.start_us) / 1e6)) for c in cues]
        if len(intervals) > 8:
            intervals = [intervals[round(i * (len(intervals) - 1) / 7)] for i in range(8)]
        reference = _rms(base, intervals or [(0, min(20, data["duration_us"] / 1e6))], check_cancel)
        music = _rms(bgm, [(0, min(20, ff.probe(bgm)["duration_us"] / 1e6))], check_cancel)
        if music < 1e-7:
            raise ValueError("选中的 BGM 是静音")
        ratio = options.get("bgm_ratio", 0.4)
        gain = min(8.0, (reference if reference > 1e-5 else 0.03) * ratio / music)
        args += ["-stream_loop", "-1", "-i", bgm]
        total = data["duration_us"] / 1e6
        fc = (f"[0:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
              f"asplit=2[voice][side];[1:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
              f"volume={gain:.8f},"
              f"atrim=duration={total:.9f},asetpts=PTS-STARTPTS,"
              f"afade=t=out:st={max(0,total-0.8):.6f}:d=0.8[bg];"
              "[bg][side]sidechaincompress=threshold=0.04:ratio=2:attack=20:release=300[duck];"
              "[voice][duck]amix=inputs=2:duration=first:dropout_transition=0,volume=2,"
              "alimiter=limit=0.95:level=false:attack=1[aout]")
        args += ["-filter_complex", fc, "-map", "0:v:0", "-map", "[aout]"]
        mix = {"path": bgm, "ratio": ratio, "reference_rms": reference, "music_rms": music,
               "gain": gain, "ducking": True, "reference": "对白时段原声，可能含原有音乐"}
    else:
        args += ["-map", "0:v:0", "-map", "0:a:0"]
    if cues and options.get("burn_subtitles", True):
        args += ["-vf", sub.burn_filter(str(ass)), "-c:v", "libx264", "-preset", "veryfast",
                 "-crf", "20", "-pix_fmt", "yuv420p", "-threads", "4"]
    else:
        args += ["-c:v", "copy"]
    temp = folder / f"{stem}.partial.mp4"
    args += ["-c:a", "aac", "-b:a", "192k", "-t", f"{data['duration_us']/1e6:.9f}",
             "-movflags", "+faststart", temp]
    progress({"stage": "rendering", "message": "导出成片与独立字幕"})
    run_ffmpeg(args, check_cancel)
    probe = ff.probe(str(temp))
    if not probe["has_video"] or abs(probe["duration_us"] - data["duration_us"]) > 150000:
        raise RuntimeError("导出时长校验失败")
    temp.replace(output)
    review = data.get('dialogue_review') or {}
    originals = data.get('original_cues', [])
    review_times = {(originals[i]['start_us'], originals[i]['end_us'])
                    for i in review.get('review_indices', []) if i < len(originals)}
    result = {"video": str(output), "srt": str(srt), "ass": str(ass),
              "timeline": str(folder / f"{stem}.timeline.json"), "duration_us": data["duration_us"],
              "width": data["width"], "height": data["height"], "subtitle_count": len(cues),
              "low_confidence_count": sum((c.confidence is not None and c.confidence < 0.65)
                                          or (c.start_us, c.end_us) in review_times for c in cues),
              "dialogue_corrected_count": (data.get('dialogue_review') or {}).get('corrected_cues', 0),
              "bgm": mix, "rendered_revision": data["manual_revision"], "subtitle_style": style}
    save_json(folder / "result.json", result)
    return result
