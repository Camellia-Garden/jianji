"""本地词级语音识别、停顿断句及可复用缓存。"""
from __future__ import annotations
from dataclasses import asdict
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
import hashlib
import json
import os
import re
import tempfile
import threading
import wave
from .subtitle import Cue, Word, words_to_cues
from .drama import fingerprint
from . import ffmpeg_tools as ff

_LOCK = threading.Lock()
MODELS = Path(__file__).resolve().parent / "models"
CACHE_VERSION = 7


def normalize_hotwords(prompt):
    """术语以空格分隔，避免把重复标点的提示文本当成台词解码。"""
    terms = re.split(r'[\s，,。.;；!?！？、]+', (prompt or '').strip())
    return ' '.join(dict.fromkeys(term for term in terms if term)) or None


def recognition_quality(segments):
    """检测已复现的词级尾句丢失与极低概率重复，不评判同音词是否正确。"""
    missing, letters, weighted_probability = 0, 0, 0.0
    clean = lambda text: ''.join(c.casefold() for c in text if c.isalnum())
    for segment in segments:
        full = clean(segment.text)
        aligned = clean(''.join(w.word for w in segment.words or []))
        matched = sum(block.size for block in SequenceMatcher(None, full, aligned, autojunk=False).get_matching_blocks())
        missing += len(full) - matched
        for word in segment.words or []:
            count = len(clean(word.word))
            letters += count
            weighted_probability += count * float(word.probability)
    probability = weighted_probability / letters if letters else 0.0
    suspicious = missing >= 2 or (letters > 0 and probability < .15)
    return suspicious, missing, probability


def recommended_model():
    installed = {m['name'] for m in local_models()}
    return next((name for name in ('large-v3-turbo', 'medium', 'small', 'tiny') if name in installed), 'small')


def parse_corrections(text):
    pairs = []
    for line in (text or '').splitlines():
        if not line.strip():
            continue
        parts = line.replace('→', '=').split('=', 1)
        if len(parts) != 2 or not all(p.strip() for p in parts):
            raise ValueError('错词纠正请每行填写：错误词=正确词')
        old, new = (p.strip() for p in parts)
        if len(old) > 80 or len(new) > 80:
            raise ValueError('单条纠正词不应超过80字')
        pairs.append((old, new))
    if len(pairs) > 100:
        raise ValueError('错词纠正最多100条')
    return pairs


def local_models() -> list[dict]:
    return [{"name": p.name.removeprefix("faster-whisper-"), "path": str(p)}
            for p in sorted(MODELS.glob("faster-whisper-*"))
            if all((p / f).is_file() for f in ("model.bin", "config.json", "tokenizer.json"))
            and any((p / f).is_file() for f in ('vocabulary.txt', 'vocabulary.json'))]


def _resolve_model(model_size: str) -> str:
    env = os.environ.get("JY_WHISPER_MODEL")
    path = Path(env) if env else MODELS / f"faster-whisper-{model_size}"
    if not (path / "model.bin").is_file():
        raise RuntimeError(f"未安装字幕模型 {model_size}。请运行 tools/download_asr.py {model_size}，或设置 JY_WHISPER_MODEL。")
    return str(path.resolve())


@lru_cache(maxsize=1)
def _load_model(path, device, compute_type):
    from faster_whisper import WhisperModel
    return WhisperModel(path, device=device, compute_type=compute_type, cpu_threads=4)


def _read_audio(wav):
    """读取已由 FFmpeg 转换的 PCM，避免 Whisper 再通过 PyAV 解码。"""
    import numpy as np

    with wave.open(str(wav), 'rb') as source:
        if (source.getnchannels(), source.getsampwidth(), source.getframerate()) != (1, 2, 16000):
            raise ValueError('字幕识别音频须为 16 kHz 单声道 PCM16')
        samples = source.readframes(source.getnframes())
    return np.frombuffer(samples, dtype='<i2').astype(np.float32) / 32768.0


def transcribe(media_path: str, *, model_size="tiny", language=None, device="cpu",
               compute_type="int8", workdir=None, cache_dir=None, progress=None,
               check_cancel=None, initial_prompt=None, corrections="") -> list[Cue]:
    replacements = parse_corrections(corrections)
    model_ref = _resolve_model(model_size)
    model_stat = (Path(model_ref) / "model.bin").stat()
    signature = {"source": fingerprint(media_path), "model": model_ref,
                 "model_size": model_stat.st_size, "model_mtime": model_stat.st_mtime_ns,
                 "language": language, "prompt": initial_prompt, "corrections": replacements,
                 "device": device, "compute_type": compute_type, "version": CACHE_VERSION}
    cache = None
    if cache_dir:
        key = hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()
        cache = Path(cache_dir) / f"{key}.json"
        if cache.is_file():
            try:
                data = json.loads(cache.read_text(encoding="utf-8"))
                cues = [Cue(**c) for c in data["cues"]]
                if progress: progress({"stage": "cached", "message": "复用已识别字幕"})
                return cues
            except (ValueError, KeyError, TypeError):
                pass
    if check_cancel: check_cancel()
    if progress: progress({"stage": "recognizing", "message": f"加载 {model_size}，识别台词与词级时间"})
    while not _LOCK.acquire(timeout=0.25):
        if check_cancel: check_cancel()
    try:
        if check_cancel: check_cancel()
        source_duration_us = ff.probe(media_path)['duration_us']
        with tempfile.TemporaryDirectory(prefix="jyasr_", dir=workdir) as tmp:
            wav = str(Path(tmp) / "audio.wav")
            ff.run([ff.ffmpeg_bin(), "-y", "-i", media_path, "-vn", "-ac", "1",
                    "-ar", "16000", "-af", "apad=pad_dur=0.5", "-c:a", "pcm_s16le", wav])
            audio = _read_audio(wav)
            model = _load_model(model_ref, device, compute_type)
            def recognize(prompt, hotwords):
                stream, metadata = model.transcribe(
                    audio, language=language, beam_size=5, word_timestamps=True,
                    vad_filter=True, vad_parameters={"min_silence_duration_ms": 500, "speech_pad_ms": 250},
                    condition_on_previous_text=False, initial_prompt=prompt,
                    hotwords=hotwords, temperature=0.0)
                result = []
                for segment in stream:
                    if check_cancel: check_cancel()
                    result.append(segment)
                    if progress:
                        duration = max(0, metadata.duration - .5)
                        progress({"stage": "recognizing", "seconds": min(segment.end, duration),
                                  "total_seconds": duration, "message": "正在识别对白"})
                return result, metadata

            segments, info = recognize(initial_prompt, normalize_hotwords(initial_prompt))
            quality = recognition_quality(segments)
            if quality[0]:
                if check_cancel: check_cancel()
                if progress:
                    progress({"stage": "recognizing", "message": "检测到漏词或异常重复，正在复核识别"})
                retry, retry_info = recognize(None, None)
                retry_quality = recognition_quality(retry)
                # 空白重试不能替换有台词的结果；先保证词级覆盖，再比较置信度。
                if retry and (retry_quality[1], -retry_quality[2]) < (quality[1], -quality[2]):
                    segments, info, quality = retry, retry_info, retry_quality
                if quality[1] >= 2:
                    raise RuntimeError('识别台词与词级时间仍不一致，为避免漏字幕已停止本集。请换用其他识别模型重新创建任务。')
            words = []
            converter = None
            if info.language == "zh":
                try:
                    from opencc import OpenCC
                    converter = OpenCC("t2s")
                except ImportError:
                    pass
            for segment in segments:
                if check_cancel: check_cancel()
                for word in segment.words or []:
                    text = converter.convert(word.word) if converter else word.word
                    words.append(Word(round(word.start * 1e6), round(word.end * 1e6),
                                      text, float(word.probability)))
            cues = words_to_cues(words)
            # AAC解码补齐可能比容器时长多不足一毫秒，边界以原媒体为准。
            duration_us = min(source_duration_us, round(max(0, info.duration - .5) * 1e6))
            cues = [Cue(c.start_us, min(c.end_us, duration_us), c.text, c.confidence)
                    for c in cues if c.start_us < duration_us]
            for cue in cues:
                for old, new in replacements:
                    cue.text = cue.text.replace(old, new)
    finally:
        _LOCK.release()
    if cache:
        cache.parent.mkdir(parents=True, exist_ok=True)
        temp = cache.with_suffix(".tmp")
        temp.write_text(json.dumps({"signature": signature, "cues": [asdict(c) for c in cues]},
                                   ensure_ascii=False), encoding="utf-8")
        temp.replace(cache)
    return cues
