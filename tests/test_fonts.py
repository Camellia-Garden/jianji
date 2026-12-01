import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.drama_api import create_router
from engine import fonts
from engine.subtitle import normalize_style, write_ass, burn_filter, Cue


class FontTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.font_data=(fonts.FONT_DIR/'MaShanZheng-Regular.ttf').read_bytes()

    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.patches=[patch.object(fonts,'FONT_DIR',self.root/'fonts'),
                      patch.object(fonts,'CATALOG',self.root/'catalog.json')]
        for p in self.patches:p.start()
        app=FastAPI();app.include_router(create_router(None));self.client=TestClient(app)

    def tearDown(self):
        self.client.close()
        for p in reversed(self.patches):p.stop()
        self.temp.cleanup()

    def test_import_list_download_and_duplicate(self):
        result=self.client.post('/api/drama/fonts/import',files={'file':('../../evil.ttf',self.font_data)})
        self.assertEqual(result.status_code,200,result.text)
        font=result.json();self.assertEqual(font['font_name'],'Ma Shan Zheng')
        self.assertTrue(fonts.font_path(font['id']).is_relative_to(self.root/'fonts'))
        self.assertEqual(self.client.get(font['url']).content,self.font_data)
        duplicate=self.client.post('/api/drama/fonts/import',files={'file':('font.ttf',self.font_data)}).json()
        self.assertEqual(duplicate['id'],font['id'])
        self.assertEqual(len(self.client.get('/api/drama/fonts').json()['fonts']),2)
        self.assertEqual(normalize_style({'font_name':font['font_name']})['font_name'],'Ma Shan Zheng')
        self.assertEqual(self.client.get('/api/drama/fonts/missing/file').status_code,404)

    def test_import_invalid_or_oversized_data(self):
        for name,data in [('font.exe',self.font_data),('font.ttf',b'not a font')]:
            self.assertEqual(self.client.post('/api/drama/fonts/import',files={'file':(name,data)}).status_code,400)
        with patch.object(fonts,'MAX_FONT_BYTES',4):
            with self.assertRaises(ValueError):fonts.import_font('font.ttf',self.font_data)
        self.assertFalse((self.root/'fonts').exists())

    def test_large_size_font_and_outline_reach_ass(self):
        imported=fonts.import_font('font.ttf',self.font_data)
        style=normalize_style({'font_size_ratio':.35,'font_name':imported['font_name'],
                               'outline':8,'outline_color':'#123456','shadow':6})
        path=self.root/'subtitle.ass'
        write_ass([Cue(0,1000000,'大字')],str(path),width=1920,height=1080,**style)
        text=path.read_text(encoding='utf-8')
        self.assertIn('Ma Shan Zheng,378,',text)
        self.assertIn('&H00563412',text)
        self.assertIn(',8.0,6.0,2,',text)
        self.assertIn('fontsdir=',burn_filter(str(path)))
        self.assertEqual(normalize_style({'font_size_ratio':.01})['font_size_ratio'],.01)

    def test_reject_unavailable_or_injected_font_and_bad_style(self):
        for style in [{'font_name':'missing'},{'font_name':'bad,0,0'},
                      {'font_size_ratio':.351},{'font_size_ratio':.009},
                      {'shadow':float('nan')},{'outline_color':'red'}]:
            with self.assertRaises(ValueError):normalize_style(style)
        old={'color':'#ffffff','outline':2,'bold':True,'font_size_ratio':.04,
             'position_x_ratio':.5,'position_y_ratio':.92}
        self.assertEqual(normalize_style(old)['font_name'],'Microsoft YaHei')

    def test_ascii_relative_path_for_old_ffmpeg(self):
        (self.root/'fonts').mkdir()
        with patch('engine.fonts.os.path.relpath',return_value='app/data/fonts'):
            self.assertEqual(fonts.renderer_font_dir(),'app/data/fonts')


if __name__=='__main__':unittest.main()
