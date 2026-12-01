import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace as Obj
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.server import app
from engine.agent import EditorAgent
from engine.agent_tools import EditSession, build_tools
from engine.model import VideoMaterial, Segment, TimeRange
from engine.subtitle import Cue


class ApiTests(unittest.TestCase):
    def setUp(self): self.client=TestClient(app)

    def test_ranges(self):
        with tempfile.TemporaryDirectory() as folder, patch('app.server.OUTPUTS', Path(folder)):
            sample = bytes(range(64))
            (Path(folder) / 'sample.mp4').write_bytes(sample)
            url = '/api/preview/sample.mp4'
            response=self.client.get(url,headers={"Range":"bytes=0-31"})
            self.assertEqual(response.status_code,206)
            self.assertEqual(response.content,sample[:32])
            self.assertEqual(response.headers['content-range'],'bytes 0-31/64')
            suffix=self.client.get(url,headers={"Range":"bytes=-16"})
            self.assertEqual(suffix.status_code,206)
            self.assertEqual(suffix.content,sample[-16:])
            invalid=self.client.get(url,headers={"Range":"bytes=999999999-"})
            self.assertEqual(invalid.status_code,416)

    def test_foreign_webpage_cannot_scan(self):
        response=self.client.post("/api/drama/projects",json={"directory":str(Path.cwd())},
                                  headers={"Origin":"https://unrelated.example"})
        self.assertEqual(response.status_code,403)

    def test_input_errors(self):
        self.assertEqual(self.client.post("/api/chat",json={}).status_code,422)
        self.assertEqual(self.client.get("/api/drama/jobs/not-a-job").status_code,404)

    def test_stream_events(self):
        class FakeAgent:
            session=Obj(summary=lambda:{"video_clips":1})
            def chat(self,text,refs,emit):
                emit({"type":"tool","name":"scan_episodes","args":{}})
                emit({"type":"tool_result","name":"scan_episodes","result":"{}"})
                return {"reply":"任务已提交","events":[],"rendered":None}
        with patch("app.server._sessions",{"fake":FakeAgent()}):
            r=self.client.post("/api/chat",json={"session_id":"fake","text":"处理全部"})
        events=[json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
        self.assertEqual([e["type"] for e in events],["tool","tool_result","complete"])


class AgentTests(unittest.TestCase):
    def test_subtitles_follow_trimmed_reused_clip(self):
        session=EditSession()
        session.tl.add_material(VideoMaterial("a","sample.mp4",duration_us=8000000))
        session.vt.add(Segment("a",TimeRange(10000000,2000000),TimeRange(2000000,4000000),speed=2))
        _,dispatch=build_tools(session)
        with patch.object(session,"resolve",return_value="sample.mp4"),patch("engine.transcribe.transcribe",return_value=[Cue(3000000,4000000,"台词")]):
            dispatch["auto_subtitle_from"]({"path":"sample.mp4"})
        cue=session.tt.segments[0]
        self.assertEqual((cue.target.start,cue.target.end),(10500000,11000000))

    def test_clear_keeps_directory(self):
        s=EditSession();s.media_dir="sample";_,d=build_tools(s);d["clear"]({})
        self.assertEqual(s.media_dir,"sample")

    def test_function_call_dispatch(self):
        seen=[]
        tools=[{"type":"function","function":{"name":"process_episodes","description":"test","parameters":{"type":"object","properties":{}}}}]
        def process(args):seen.append(args);return '{"ok":true,"job_id":"test"}'
        agent=EditorAgent("http://localhost:1/v1","fake","test",drama_tools=(tools,{"process_episodes":process}))
        call=Obj(id="call-1",function=Obj(name="process_episodes",arguments='{"episodes":[1,2]}'))
        responses=[Obj(choices=[Obj(message=Obj(content="",tool_calls=[call]))]),
                   Obj(choices=[Obj(message=Obj(content="已排队",tool_calls=None))])]
        with patch.object(agent.client.chat.completions,"create",side_effect=responses):
            result=agent.chat("剪第1和2集")
        self.assertEqual(seen,[{"episodes":[1,2]}])
        self.assertEqual(result["reply"],"已排队")
        agent.client.close()


if __name__=="__main__":unittest.main()
