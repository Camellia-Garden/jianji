import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from app import server
from app.drama_jobs import DramaManager
from engine.agent import EditorAgent
from engine.agent_tools import build_tools
from engine.drama_tools import build_drama_tools


class ConversationTests(unittest.TestCase):
    def test_settings_update_preserves_history_timeline_and_batch_reference(self):
        agent = EditorAgent('http://localhost:1/v1', 'test', 'test')
        try:
            agent.history.append({'role': 'user', 'content': '剪第一集'})
            timeline = agent.session.tl
            agent.batch_state['job_id'] = 'a' * 16
            agent.set_context('new-source', ([], {}), {'canvas': '16:9', 'output_dir': 'new-output'})
            self.assertEqual(agent.history[1]['content'], '剪第一集')
            self.assertIs(agent.session.tl, timeline)
            self.assertEqual(agent.batch_state['job_id'], 'a' * 16)
            self.assertEqual(agent.session.output_dir, 'new-output')
            self.assertIn('16:9', agent.history[0]['content'])
            self.assertEqual(len(agent.tools), len(agent.base_tools))
        finally:
            agent.client.close()

    def test_dialogue_options_reach_batch_and_followup_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / 'source'; source.mkdir()
            (source / '1 01.mp4').write_bytes(b'source')
            manager = DramaManager(root / 'data')
            try:
                project = manager.register(str(source)); state = {}
                defaults = {'subtitles': True, 'canvas': 'source', 'subtitle_style': {'font_name': 'ZCOOL KuaiLe', 'outline': 3}}
                _, dispatch = build_drama_tools(manager, project['id'], defaults, state)
                with patch.object(manager, '_submit'):
                    result = json.loads(dispatch['process_episodes']({'episodes': [1], 'subtitles': False,
                        'canvas': '16:9', 'bgm_ratio': .4, 'subtitle_style': {'font_size_ratio': .2}}))
                job = manager.get(result['job_id'])
                self.assertFalse(job['options']['subtitles'])
                self.assertEqual(job['options']['canvas'], '16:9')
                self.assertEqual(job['options']['subtitle_style']['font_name'], 'ZCOOL KuaiLe')
                self.assertEqual(job['options']['subtitle_style']['font_size_ratio'], .2)
                _, updated = build_drama_tools(manager, project['id'], {}, state)
                status = json.loads(updated['get_batch_status']({}))
                self.assertEqual(status['job_id'], job['id'])
            finally:
                manager.close()

    def test_generic_render_uses_selected_output_and_serves_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            agent = EditorAgent('http://localhost:1/v1', 'test', 'test')
            try:
                agent.set_context(tmp, options={'output_dir': tmp})
                _, dispatch = build_tools(agent.session)
                from engine.model import VideoMaterial, Segment, TimeRange
                agent.session.tl.add_material(VideoMaterial('a', 'source.mp4', duration_us=1000000))
                agent.session.vt.add(Segment('a', TimeRange(0, 1000000)))
                def render(timeline, output, **kwargs): Path(output).write_bytes(b'generated-video')
                with patch('engine.agent_tools.compose.compose', side_effect=render):
                    result = json.loads(dispatch['render']({'output': 'movie.mp4'}))
                self.assertEqual(Path(result['video_path']).parent, Path(tmp))
                agent.last_render = result['video_path']
                agent.render_outputs['first'] = result['video_path']
                newer = Path(tmp) / 'newer.mp4'; newer.write_bytes(b'new-video')
                agent.render_outputs['second'] = str(newer)
                with patch.object(server, '_sessions', {'test': agent}), TestClient(server.app) as client:
                    self.assertEqual(client.get('/api/session/test/output').content, b'generated-video')
                    self.assertEqual(client.get('/api/session/test/output?version=first').content, b'generated-video')
                    self.assertEqual(client.get('/api/session/test/output?version=second').content, b'new-video')
                    self.assertEqual(client.get('/api/session/test/output?version=unknown').status_code, 404)
                    self.assertEqual(client.get('/api/session/missing/output').status_code, 404)
                dispatch['clear']({})
                self.assertEqual(agent.session.output_dir, tmp)
            finally:
                agent.client.close()


if __name__ == '__main__': unittest.main()
