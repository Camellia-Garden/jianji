import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.drama_jobs import DramaManager
from app.drama_api import create_router
from engine.drama_render import save_json
from engine.drama_export import publish
from engine.subtitle import Cue, normalize_style, write_ass, words_to_cues, Word
from engine.transcribe import parse_corrections, local_models, normalize_hotwords, recognition_quality, transcribe


class WorkbenchV2Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root/'素材'
        self.source.mkdir()
        (self.source/'第1集01.mp4').write_bytes(b'source')
        self.manager = DramaManager(self.root/'data')
        self.project = self.manager.register(str(self.source))
        app = FastAPI()
        app.include_router(create_router(self.manager))
        self.client = TestClient(app)

    def tearDown(self):
        self.client.close()
        self.manager.close()
        self.temp.cleanup()

    def job(self, options=None):
        with patch.object(self.manager, '_submit'):
            return self.manager.create(self.project['id'], options={'subtitles':False, **(options or {})})

    def test_external_output_is_unique_and_preserves_unrelated_files(self):
        output=self.root/'我的成片'
        output.mkdir()
        unrelated=output/'第001集.mp4';unrelated.write_bytes(b'keep')
        first=self.job({'output_dir':str(output),'title':'同名任务'})
        second=self.job({'output_dir':str(output),'title':'同名任务'})
        self.assertNotEqual(first['output_dir'], second['output_dir'])
        self.assertEqual(Path(first['output_dir']).parent,output)
        folder=self.manager.episode_folder(first['id'],1);folder.mkdir(parents=True)
        files={}
        for key,ext in [('video','mp4'),('srt','srt'),('ass','ass'),('timeline','timeline.json')]:
            path=folder/f'第001集.{ext}';path.write_bytes(key.encode());files[key]=str(path)
        result=publish(files,first['output_dir'],lambda:None)
        self.manager.jobs[first['id']]['episodes'][0]['result']=result
        self.assertEqual(unrelated.read_bytes(),b'keep')
        self.assertEqual(Path(result['video']).read_bytes(),b'video')
        self.assertEqual(self.client.get(f"/api/drama/jobs/{first['id']}/episodes/1/file/video").content,b'video')

    def test_delete_is_persistent_soft_delete_and_can_restore(self):
        j=self.job();folder=self.manager.episode_folder(j['id'],1);folder.mkdir(parents=True)
        output=folder/'第001集.mp4';output.write_bytes(b'keep output')
        self.assertEqual(self.client.delete('/api/drama/jobs/'+j['id']).status_code,200)
        self.assertEqual(self.manager.list(),[])
        self.assertEqual(output.read_bytes(),b'keep output')
        restored=DramaManager(self.root/'data')
        try:
            self.assertEqual(restored.list(),[])
            restored.restore(j['id'])
            self.assertEqual(restored.list()[0]['id'],j['id'])
        finally:restored.close()

    def test_cannot_remove_running_job(self):
        j=self.job();self.manager.active.add(j['id'])
        try:self.assertEqual(self.client.delete('/api/drama/jobs/'+j['id']).status_code,400)
        finally:self.manager.active.discard(j['id'])
        self.assertEqual(len(self.manager.list()),1)

    def test_directory_vocabulary_is_scoped_and_can_be_cleared(self):
        save_json(self.root/'data/subtitle_vocabularies.json', {str(self.source):{
            'glossary':'陈简，土路，堰塘。','corrections':'陈姐=陈简'}})
        self.assertEqual(self.manager.refresh_project(self.project['id'])['subtitle_vocabulary']['glossary'],
                         '陈简，土路，堰塘。')
        self.assertEqual(self.job()['options']['corrections'],'陈姐=陈简')
        self.assertEqual(self.job({'corrections':''})['options']['corrections'],'')
        self.assertEqual(self.manager.vocabulary(self.root/'other'),{})

    def test_style_and_cues_saved_together_and_legacy_default(self):
        j=self.job();folder=self.manager.episode_folder(j['id'],1)
        save_json(folder/'episode.json',{'duration_us':2000000,'cues':[],'manual_revision':0})
        root=f"/api/drama/jobs/{j['id']}/episodes/1/subtitles"
        self.assertEqual(self.client.get(root).json()['subtitle_style'],normalize_style())
        style={'font_size_ratio':.08,'position_x_ratio':.4,'position_y_ratio':.7}
        rows=[{'start_us':0,'end_us':1000000,'text':'我去，陈简！'}]
        r=self.client.put(root,json={'cues':rows,'style':style})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['subtitle_style'],normalize_style(style))
        self.assertEqual(r.json()['cues'][0]['text'],'我去，陈简！')
        self.assertTrue(self.manager.get(j['id'])['episodes'][0]['needs_render'])
        before=(folder/'episode.json').read_bytes()
        self.assertEqual(self.client.put(root,json={'cues':rows,'style':{'font_size_ratio':10}}).status_code,400)
        self.assertEqual((folder/'episode.json').read_bytes(),before)

    def test_rerender_does_not_retranscribe_or_reset_manual_edits(self):
        j=self.job();folder=self.manager.episode_folder(j['id'],1)
        save_json(folder/'episode.json',{'manual_revision':3,'cues':[{'text':'人工校正'}]})
        (folder/'base.mkv').write_bytes(b'base')
        self.manager.jobs[j['id']]['episodes'][0]['needs_render']=True
        import threading
        self.manager.cancel_flags[j['id']]=threading.Event()
        with patch('app.drama_jobs.prepare_episode') as prepare, patch('app.drama_jobs.render_episode',return_value={'video':str(folder/'final.mp4')}) as render:
            self.manager._run(j['id'])
        prepare.assert_not_called();render.assert_called_once()
        self.assertEqual(json.loads((folder/'episode.json').read_text())['manual_revision'],3)

    def test_ass_has_explicit_matching_size_position_and_safe_text(self):
        target=self.root/'字幕.ass'
        style=normalize_style({'font_size_ratio':.06,'position_x_ratio':.3,'position_y_ratio':.8})
        write_ass([Cue(0,1000000,r'台词{\pos(0,0)}')],str(target),width=1920,height=1080,**style)
        text=target.read_text(encoding='utf-8')
        self.assertIn('Microsoft YaHei,64,',text)
        self.assertIn(r'{\an2\pos(576,864)}',text)
        self.assertIn('台词pos0 0',text)
        self.assertEqual(text.count(r'\pos('),1)  # 文本不能注入ASS控制指令

    def test_style_and_correction_validation(self):
        for style in [{'position_y_ratio':1.5},{'font_size_ratio':float('nan')},{'color':'evil'},{'bold':'false'}]:
            with self.assertRaises(ValueError):normalize_style(style)
        self.assertEqual(parse_corrections('土鹿=土路\n燕堂→堰塘'),[('土鹿','土路'),('燕堂','堰塘')])
        with self.assertRaises(ValueError):parse_corrections('不完整')

    def test_short_comma_phrase_does_not_become_tiny_cue(self):
        cues=words_to_cues([Word(0,300000,'陈简，'),Word(350000,900000,'你出来看看。')])
        self.assertEqual(len(cues),1)
        self.assertEqual(cues[0].text,'陈简，你出来看看。')

    def test_local_model_supports_json_vocabulary(self):
        folder=self.root/'models/faster-whisper-large-v3-turbo';folder.mkdir(parents=True)
        for name in ['model.bin','config.json','tokenizer.json','vocabulary.json']:(folder/name).touch()
        with patch('engine.transcribe.MODELS',folder.parent):
            self.assertEqual(local_models()[0]['name'],'large-v3-turbo')

    def test_hotwords_strip_punctuation_and_deduplicate(self):
        self.assertEqual(normalize_hotwords('陈简，土路，堰塘。\n陈简'), '陈简 土路 堰塘')
        self.assertIsNone(normalize_hotwords(''))
        self.assertEqual(normalize_hotwords('New York; Alice'), 'New York Alice')

    def test_detect_word_alignment_dropping_tail_or_repetition(self):
        def segment(full, aligned, probability=.9):
            return SimpleNamespace(text=full, words=[SimpleNamespace(word=aligned, probability=probability)])
        self.assertFalse(recognition_quality([segment('陈简,你出来看一下。', '陈简你出来看一下')])[0])
        self.assertTrue(recognition_quality([segment('陈简�你出来看一下。', '陈简')])[0])
        self.assertTrue(recognition_quality([segment('陈简Ｂ土Ｂ土简','陈简Ｂ土Ｂ土简',.001)])[0])
        self.assertFalse(recognition_quality([])[0])

    def test_transcribe_retries_missing_words_and_applies_only_requested_corrections(self):
        model_file=self.root/'model.bin';model_file.touch()
        def segment(text, aligned):
            return SimpleNamespace(text=text, end=1.8, words=[SimpleNamespace(
                word=aligned, start=.2, end=1.8, probability=.9)])
        bad=segment('陈姐，你出来看一下。', '陈姐')
        good=segment('陈姐，你出来看一下。', '陈姐，你出来看一下。')
        info=SimpleNamespace(language='zh',duration=2.5)
        with patch('engine.transcribe._resolve_model',return_value=str(self.root)), \
             patch('engine.transcribe._read_audio'), \
             patch('engine.transcribe.ff.run'),patch('engine.transcribe.ff.probe',return_value={'duration_us':1799500}), \
             patch('engine.transcribe._load_model') as load:
            load.return_value.transcribe.side_effect=[(iter([bad]),info),(iter([good]),info)]
            cues=transcribe(str(self.source/'第1集01.mp4'),initial_prompt='陈简，土路。',
                            corrections='陈姐=陈简',cache_dir=self.root/'cache')
            self.assertEqual(cues[0].text,'陈简，你出来看一下。')
            self.assertEqual((cues[0].start_us,cues[0].end_us),(200000,1799500))
            self.assertEqual(load.return_value.transcribe.call_count,2)
            self.assertEqual(load.return_value.transcribe.call_args_list[0].kwargs['hotwords'],'陈简 土路')
            self.assertIsNone(load.return_value.transcribe.call_args.kwargs['initial_prompt'])
            self.assertEqual(transcribe(str(self.source/'第1集01.mp4'),initial_prompt='陈简，土路。',
                corrections='陈姐=陈简',cache_dir=self.root/'cache'),cues)
            self.assertEqual(load.return_value.transcribe.call_count,2)

    def test_unresolved_missing_words_cannot_be_cached_as_success(self):
        (self.root/'model.bin').touch()
        bad=SimpleNamespace(text='陈简，你出来看一下。',end=1,words=[SimpleNamespace(
            word='陈简',start=.2,end=1,probability=.9)])
        info=SimpleNamespace(language='zh',duration=2.5)
        with patch('engine.transcribe._resolve_model',return_value=str(self.root)), \
             patch('engine.transcribe._read_audio'), \
             patch('engine.transcribe.ff.run'),patch('engine.transcribe.ff.probe',return_value={'duration_us':2000000}), \
             patch('engine.transcribe._load_model') as load:
            load.return_value.transcribe.side_effect=[(iter([bad]),info),(iter([]),info)]
            with self.assertRaisesRegex(RuntimeError,'词级时间'):
                transcribe(str(self.source/'第1集01.mp4'),cache_dir=self.root/'cache')
        self.assertFalse((self.root/'cache').exists())


if __name__=='__main__':unittest.main()
