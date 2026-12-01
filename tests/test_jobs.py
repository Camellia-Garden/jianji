import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.drama_api import create_router
from app.drama_jobs import DramaManager
from engine.drama_render import save_json
from engine.drama_tools import build_drama_tools


class JobsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.source=self.root/"source"
        self.source.mkdir()
        (self.source/"1 01.mp4").write_bytes(b"source")
        self.manager=DramaManager(self.root/"data")
        self.project=self.manager.register(str(self.source))

    def tearDown(self):
        self.manager.close()
        self.temp.cleanup()

    def wait(self,jid):
        for _ in range(200):
            if jid not in self.manager.active:return self.manager.get(jid)
            time.sleep(.01)
        self.fail("job did not finish")

    def test_reject_unknown_episode_and_ratio(self):
        with self.assertRaises(ValueError):
            self.manager.create(self.project["id"],[9],{"subtitles":False})
        with self.assertRaises(ValueError):
            self.manager.create(self.project["id"],options={"subtitles":False,"bgm_ratio":float("nan")})

    def test_failed_task_persisted_and_retryable(self):
        with patch("app.drama_jobs.prepare_episode",side_effect=ValueError("broken input")):
            job=self.manager.create(self.project["id"],options={"subtitles":False})
            done=self.wait(job["id"])
        self.assertEqual(done["status"],"failed")
        self.assertIn("broken input",done["episodes"][0]["error"])
        restored=DramaManager(self.root/"data")
        try:self.assertEqual(restored.get(job["id"])["status"],"failed")
        finally:restored.close()

    def test_restart_converts_active_to_interrupted(self):
        jid="a"*16
        save_json(self.root/"data/jobs"/jid/"job.json",{"id":jid,"status":"running","episodes":[]})
        restored=DramaManager(self.root/"data")
        try:self.assertEqual(restored.get(jid)["status"],"interrupted")
        finally:restored.close()

    def test_no_path_traversal(self):
        with self.assertRaises(ValueError):self.manager.project("../secret")

    def test_scan_tool_reads_current_directory(self):
        _, dispatch = build_drama_tools(self.manager, self.project['id'], {})
        (self.source / '1 01.mp4').unlink()
        (self.source / '2 02.mp4').write_bytes(b'new source')
        result = json.loads(dispatch['scan_episodes']({}))
        self.assertEqual([e['episode'] for e in result['episodes']], [2])
        self.assertEqual(result['episodes'][0]['shots'], [2])
        self.assertTrue(result['episodes'][0]['ready'])
        self.assertEqual(result['episodes'][0]['clips'][0]['name'], '2 02.mp4')
        self.assertEqual(result['total_clips'], 1)
        self.assertEqual(self.manager.project(self.project['id'])['episodes'][0]['episode'], 2)

    def test_reopen_project_refreshes_legacy_empty_scan(self):
        stale = dict(self.project, episodes=[], total_clips=0, unmatched=['1 01.mp4'])
        save_json(self.root / 'data/projects' / (self.project['id'] + '.json'), stale)
        app = FastAPI()
        app.include_router(create_router(self.manager))
        with TestClient(app) as client:
            response = client.get('/api/drama/projects/' + self.project['id'])
        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertEqual(result['id'], self.project['id'])
        self.assertEqual(result['created'], self.project['created'])
        self.assertEqual(result['total_clips'], 1)
        self.assertEqual(result['unmatched'], [])

    def test_create_rechecks_new_conflicts(self):
        (self.source / '1-01.mov').write_bytes(b'duplicate')
        with patch.object(self.manager, '_submit'), self.assertRaisesRegex(ValueError, '重复镜头号'):
            self.manager.create(self.project['id'], options={'subtitles': False})

    def test_refresh_preserves_submitted_job_snapshot(self):
        with patch.object(self.manager, '_submit'):
            job = self.manager.create(self.project['id'], options={'subtitles': False})
            (self.source / '1 02.mp4').write_bytes(b'new shot')
            later = self.manager.create(self.project['id'], options={'subtitles': False})
        self.assertEqual(len(later['episodes'][0]['clips']), 2)
        self.assertEqual(self.manager.get(job['id'])['episodes'], job['episodes'])
        self.assertEqual(len(job['episodes'][0]['clips']), 1)

    def test_process_tool_uses_current_ready_episodes(self):
        _, dispatch = build_drama_tools(self.manager, self.project['id'], {'subtitles': False})
        (self.source / '1-01.mov').write_bytes(b'duplicate')
        (self.source / '2 02.mp4').write_bytes(b'new episode')
        with patch.object(self.manager, '_submit'):
            result = json.loads(dispatch['process_episodes']({}))
        job = self.manager.get(result['job_id'])
        self.assertEqual([e['episode'] for e in job['episodes']], [2])

    def test_conversation_range_uses_selection_and_allows_explicit_override(self):
        for number in (2, 3):
            (self.source / f'{number} 01.mp4').write_bytes(b'source')
        _, dispatch = build_drama_tools(self.manager, self.project['id'],
                                        {'subtitles': False, 'selected_episodes': [3, 1]})
        process = dispatch['process_episodes']
        with patch.object(self.manager, '_submit'):
            self.assertEqual(json.loads(process({}))['episodes'], [1, 3])
            self.assertEqual(json.loads(process({'episodes': [2]}))['episodes'], [2])
            self.assertEqual(json.loads(process({'all_episodes': True}))['episodes'], [1, 2, 3])
            with self.assertRaisesRegex(ValueError, '集数列表或'):
                process({'episodes': [2], 'all_episodes': True})
            (self.source / '3-01.mov').write_bytes(b'conflicting shot')
            with self.assertRaisesRegex(ValueError, '重复镜头号'):
                process({})

    def test_conversation_empty_selection_does_not_submit_every_episode(self):
        _, dispatch = build_drama_tools(self.manager, self.project['id'],
                                        {'subtitles': False, 'selected_episodes': []})
        with patch.object(self.manager, '_submit') as submit:
            with self.assertRaisesRegex(ValueError, '没有指定可剪辑的集数'):
                dispatch['process_episodes']({})
            submit.assert_not_called()
        self.assertEqual(self.manager.list(), [])

    def test_failed_rescan_keeps_previous_snapshot(self):
        self.source.rename(self.root / 'moved-source')
        _, dispatch = build_drama_tools(self.manager, self.project['id'], {})
        with self.assertRaises(FileNotFoundError):
            dispatch['scan_episodes']({})
        self.assertEqual(self.manager.project(self.project['id']), self.project)

    def test_cancel_stops_remaining_work(self):
        def prepare(clips,folder,opts,cache,progress,check):
            while True:
                check()
                time.sleep(.01)
        with patch("app.drama_jobs.prepare_episode",side_effect=prepare):
            job=self.manager.create(self.project["id"],options={"subtitles":False})
            self.manager.cancel(job["id"])
            done=self.wait(job["id"])
        self.assertEqual(done["status"],"cancelled")


if __name__=="__main__":unittest.main()
