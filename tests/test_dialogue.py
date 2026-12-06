from dataclasses import asdict
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.dialogue_books import DialogueBooks
from app.drama_api import create_router
from app.drama_jobs import DramaManager
from engine.dialogue import correct_cues, parse_book
from engine.drama import fingerprint
from engine.drama_render import prepare_episode
from engine.subtitle import Cue
from engine.agent_tools import EditSession, build_tools
from engine.model import VideoMaterial, Segment, TimeRange


BOOK = '第01集\n阿林：“小雨，你出来看一下。”\n小雨：“这条土路一直通到外面。”\n第02集\n小雨：“今天我们去公园散步。”'


class DialogueTests(unittest.TestCase):
    def test_parse_encodings_and_flexible_formats(self):
        for encoding in ('utf-8-sig', 'utf-16', 'gb18030'):
            book = parse_book(BOOK.encode(encoding))
            self.assertEqual(list(book['episodes']), ['1', '2'])
            self.assertEqual(book['episodes']['1'][0]['speaker'], '阿林')
            self.assertEqual(book['episodes']['1'][0]['text'], '小雨，你出来看一下。')
        book = parse_book('第一集 开场\n[阿林] 你好：欢迎回来\n【小雨】：回来啦\nEP02\n没有人物名也可以\n配音\t现在开始'.encode())
        self.assertEqual(book['episodes']['1'][0]['text'], '你好：欢迎回来')
        self.assertEqual(book['episodes']['1'][1]['speaker'], '小雨')
        self.assertEqual(book['episodes']['2'][0]['speaker'], '')
        self.assertEqual(book['episodes']['2'][1]['speaker'], '配音')
        self.assertIn('*', parse_book('阿林：你好\n明天见'.encode())['episodes'])

    def test_reject_empty_duplicate_and_ambiguous_headings(self):
        for text in ('', '第01集', '第01集\n你好\n第1集\n你好', '你好\n第01集\n再见'):
            with self.assertRaises(ValueError):
                parse_book(text.encode())
        with self.assertRaises(ValueError):
            parse_book(b'\x00\x00')

    def test_correct_split_dialogue_preserving_timing_and_punctuation(self):
        lines = parse_book(BOOK.encode())['episodes']['1']
        cues = [Cue(0, 300000, '小鱼，'), Cue(350000, 1600000, '你出来看一下。'),
                Cue(1900000, 3900000, '这条土鹿一直通到外面。', .8)]
        original = [asdict(cue) for cue in cues]
        result, report = correct_cues(cues, lines)
        self.assertEqual([cue.text for cue in result], ['小雨，', '你出来看一下。', '这条土路一直通到外面。'])
        self.assertEqual([(cue.start_us, cue.end_us, cue.confidence) for cue in result],
                         [(cue.start_us, cue.end_us, cue.confidence) for cue in cues])
        self.assertEqual([asdict(cue) for cue in cues], original)
        self.assertEqual(report['corrected_cues'], 2)
        self.assertEqual(report['changes'][0]['speaker'], '阿林')

    def test_never_fills_unspoken_lines_and_keeps_short_or_unmatched_speech(self):
        lines = parse_book(BOOK.encode())['episodes']['1']
        cues = [Cue(0, 1000000, '你出来看一下。'), Cue(1100000, 1500000, '喂'),
                Cue(1700000, 3000000, '忽然开始介绍另外一个故事')]
        result, report = correct_cues(cues, lines)
        self.assertEqual(result, cues)
        self.assertEqual(len(result), 3)
        self.assertIn(2, report['review_indices'])
        self.assertEqual(correct_cues(cues, [])[0], cues)

    def test_large_rewrite_is_not_applied(self):
        lines = [{'speaker': '', 'text': '我说今天晚上准备去医院看病再回家休息', 'line': 1}]
        cues = [Cue(0, 1000000, '我说今天晚上准备去公园散步再回家休息')]
        self.assertEqual(correct_cues(cues, lines)[0], cues)

    def test_ordinary_tool_uses_reference_and_current_model_settings(self):
        session = EditSession()
        session.tl.add_material(VideoMaterial('a', '第01集01.mp4', duration_us=3000000))
        session.vt.add(Segment('a', TimeRange(0, 3000000), TimeRange(0, 3000000)))
        session.subtitle_options = {'model': 'tiny', 'language': 'zh', 'glossary': '小雨'}
        session.dialogue_book = {'name': '测试', **parse_book(BOOK.encode())}
        _, dispatch = build_tools(session)
        with patch.object(session, 'resolve', return_value='第01集01.mp4'), \
             patch('engine.transcribe.transcribe', return_value=[Cue(100000, 1500000, '小鱼，你出来看一下。')]) as asr:
            import json
            result = json.loads(dispatch['auto_subtitle_from']({'path': '第01集01.mp4'}))
        self.assertEqual(result['dialogue_review']['corrected_cues'], 1)
        self.assertEqual(asr.call_args.kwargs['model_size'], 'tiny')
        self.assertEqual(asr.call_args.kwargs['initial_prompt'], '小雨')
        self.assertEqual(session.dialogue_reviews[0]['original_cues'][0]['text'], '小鱼，你出来看一下。')
        self.assertEqual(session.tt.segments[0].target.start, 100000)


class DialogueIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / '素材'
        self.source.mkdir()
        for number in (1, 2):
            (self.source / f'第{number}集01.mp4').write_bytes(b'source')
        self.manager = DramaManager(self.root / 'data')
        app = FastAPI()
        app.include_router(create_router(self.manager))
        self.client = TestClient(app)
        self.project = self.manager.register(str(self.source))

    def tearDown(self):
        self.client.close()
        self.manager.close()
        self.temp.cleanup()

    def upload(self, text=BOOK):
        response = self.client.post('/api/drama/dialogue-books/import', files={'file': ('台词.txt', text.encode(), 'text/plain')})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_import_preview_persistence_and_invalid_file(self):
        book = self.upload()
        self.assertEqual((book['episode_count'], book['line_count']), (2, 3))
        self.assertEqual(self.client.get('/api/drama/dialogue-books').json()['books'][0]['id'], book['id'])
        preview = self.client.get('/api/drama/dialogue-books/' + book['id'] + '?episode=2').json()
        self.assertEqual(preview['preview'][0]['text'], '今天我们去公园散步。')
        self.assertEqual(DialogueBooks(self.manager.root).get(book['id'])['name'], '台词.txt')
        self.assertEqual(self.client.get('/api/drama/dialogue-books/invalid').status_code, 400)
        self.assertEqual(self.client.post('/api/drama/dialogue-books/import', files={'file': ('剧本.docx', b'zip')}).status_code, 400)

    def test_job_snapshots_book_and_unheaded_book_requires_one_episode(self):
        book = self.upload()
        with patch('app.drama_jobs._resolve_model'), patch.object(self.manager, '_submit'):
            job = self.manager.create(self.project['id'], [1, 2], {'dialogue_book_id': book['id']})
            self.assertEqual(job['dialogue_book']['episodes']['2'][0]['text'], '今天我们去公园散步。')
            single = self.upload('小雨：今天我们去公园散步。')
            with self.assertRaisesRegex(ValueError, '一次只能用于一集'):
                self.manager.create(self.project['id'], [1, 2], {'dialogue_book_id': single['id']})
            job = self.manager.create(self.project['id'], [1], {'dialogue_book_id': single['id']})
            self.assertIn('*', job['dialogue_book']['episodes'])
            job = self.manager.create(self.project['id'], [1, 2], {'dialogue_book_id': single['id'], 'dialogue_correction': False})
            self.assertIsNone(job['dialogue_book'])

    def test_episode_corrects_after_asr_and_cache_changes_with_reference(self):
        source = self.source / '第1集01.mp4'
        clips = [{'shot': 1, 'name': source.name, **fingerprint(source)}]
        lines = parse_book(BOOK.encode())['episodes']['1']
        options = {'model': 'small', 'subtitles': True, 'dialogue_lines': lines, 'dialogue_book_name': '测试台词'}
        cues = [Cue(100000, 1500000, '这条土鹿一直通到外面。')]
        folder = self.root / 'episode'

        def render(command, check):
            Path(command[-1]).write_bytes(b'fake video')

        with patch('engine.drama_render.ff.probe', return_value={'width': 320, 'height': 240, 'has_video': True, 'has_audio': True, 'duration_us': 2000000}), \
             patch('engine.drama_render.tr.transcribe', return_value=cues) as asr, \
             patch('engine.drama_render.run_ffmpeg', side_effect=render):
            data = prepare_episode(clips, folder, options, self.root / 'cache', lambda e: None, lambda: None)
            self.assertEqual(data['cues'][0]['text'], '这条土路一直通到外面。')
            self.assertEqual(data['original_cues'][0]['text'], cues[0].text)
            self.assertEqual(data['dialogue_review']['corrected_cues'], 1)
            self.assertEqual(data['cues'][0]['start_us'], 100000)
            prepare_episode(clips, folder, options, self.root / 'cache', lambda e: None, lambda: None)
            self.assertEqual(asr.call_count, 1)
            data = prepare_episode(clips, folder, {**options, 'dialogue_lines': []}, self.root / 'cache', lambda e: None, lambda: None)
            self.assertEqual(asr.call_count, 2)
            self.assertEqual(data['cues'][0]['text'], cues[0].text)
            self.assertIn('未覆盖', data['dialogue_review']['message'])


if __name__ == '__main__':
    unittest.main()
