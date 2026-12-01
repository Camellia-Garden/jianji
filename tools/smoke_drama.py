"""真实音视频集成检查：两集、混合命名、静音镜头、字幕校正和 BGM。"""
from pathlib import Path
import json
import sys
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from engine import ffmpeg_tools as ff
from engine.drama_render import run_ffmpeg
from app.drama_jobs import DramaManager
from engine.subtitle import Cue
from make_demo import make_clip

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "test_out" / ("drama_smoke_" + time.strftime("%Y%m%d_%H%M%S"))
SOURCE = RUN / "source"
SOURCE.mkdir(parents=True)
BGM = RUN / "bgm"
BGM.mkdir()

def wait(manager, jid):
    deadline = time.monotonic() + 600
    last = None
    while time.monotonic() < deadline:
        job = manager.get(jid)
        signature = (job["status"],job.get("current_episode"),job.get("message"))
        if signature != last:
            print(signature, flush=True)
            last = signature
        if job["status"] not in {"queued", "running", "cancelling"} and jid not in manager.active:
            return job
        time.sleep(.3)
    raise TimeoutError("集成测试任务超时")

for name in ("第10集01.mp4", "2 01.mp4", "10 03.mp4"):
    make_clip(SOURCE / name)
run_ffmpeg([ff.ffmpeg_bin(), "-y", "-f", "lavfi", "-i", "color=c=blue:s=320x240:r=30:d=2",
            "-an", "-c:v", "libx264", "-preset", "ultrafast", SOURCE / "10集02.mp4"])
run_ffmpeg([ff.ffmpeg_bin(), "-y", "-f", "lavfi", "-i", "sine=frequency=220:duration=3",
            "-af", "volume=0.2", BGM / "温柔_test.wav"])
manager = DramaManager(RUN / "data")
try:
    p = manager.register(str(SOURCE))
    assert [e["episode"] for e in p["episodes"]] == [2,10]
    sample = [Cue(200000, 1500000, '第一条台词。'), Cue(1800000, 2900000, '第二条台词。')]
    with patch('app.drama_jobs._resolve_model'), patch('engine.drama_render.tr.transcribe', return_value=sample):
        job = manager.create(p["id"], options={"canvas":"test","bgm_dir":str(BGM),"mood":"温柔"})
        job = wait(manager, job["id"])
    assert job["status"] == "completed", json.dumps(job,ensure_ascii=False)
    for ep in job["episodes"]:
        data = manager.subtitles(job["id"],ep["episode"])
        assert len(data["cues"]) >= 2
        assert all(c["end_us"] <= data["duration_us"] for c in data["cues"])
        assert ep["result"]["bgm"]["ratio"] == .4
        mix=ep["result"]["bgm"]
        assert abs(mix["gain"]*mix["music_rms"]/mix["reference_rms"]-.4)<.0001
        assert ff.probe(ep["result"]["video"])["has_audio"]
    data=manager.subtitles(job["id"],10)
    assert any(c["start_us"]>=10000000 for c in data["cues"]), "第二段对白字幕没有映射到拼接位置"
    assert len(data["video_track"])==3
    data["cues"][0]["text"]="大家好，字幕校正测试。"
    manager.edit_subtitles(job["id"],10,data["cues"])
    manager.resume(job["id"],10)
    job=wait(manager,job["id"])
    assert job["status"]=="completed"
    assert next(e for e in job["episodes"] if e["episode"]==10)["result"]["rendered_revision"]==1
    (RUN/"verification.json").write_text(json.dumps({"ok":True,"project_id":p["id"],"job":job},ensure_ascii=False,indent=2),encoding="utf-8")
    print("SMOKE_OK "+str(RUN),flush=True)
finally:
    manager.close()
