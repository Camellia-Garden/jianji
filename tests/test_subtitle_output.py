import json
import tempfile
import unittest
from pathlib import Path

from engine import subtitle as sub
from engine.compose import _write_ass_rich
from engine.agent_tools import EditSession, build_tools


class SubtitleOutputTests(unittest.TestCase):
    def test_punctuation_is_removed_without_changing_words_or_timing(self):
        raw = [sub.Cue(123456, 987654, '“陈简， 我去！”\n土路,堰塘……', .7),
               sub.Cue(1000000, 1200000, '，！？')]
        clean = sub.display_cues(raw)
        self.assertEqual(len(clean), 1)
        self.assertEqual(clean[0], sub.Cue(123456, 987654, '陈简 我去\n土路 堰塘', .7))
        self.assertEqual(raw[0].text, '“陈简， 我去！”\n土路,堰塘……')
        self.assertEqual(sub.clean_text('  你好﹐朋友；（试试）——结束。 '), '你好 朋友试试结束')
        self.assertEqual(sub.clean_text(sub.clean_text(raw[0].text)), clean[0].text)

    def test_srt_and_ass_share_display_text_and_skip_empty_cues(self):
        raw = [sub.Cue(123000, 987000, '陈简， 我去！'), sub.Cue(1000000, 1200000, '……')]
        with tempfile.TemporaryDirectory() as tmp:
            srt, ass = Path(tmp)/'out.srt', Path(tmp)/'out.ass'
            sub.write_srt(raw, str(srt))
            sub.write_ass(raw, str(ass), width=1280, height=720, **sub.normalize_style())
            a, b = srt.read_text(encoding='utf-8'), ass.read_text(encoding='utf-8')
            self.assertIn('00:00:00,123 --> 00:00:00,987\n陈简 我去', a)
            self.assertIn('陈简 我去', b)
            self.assertEqual(b.count('Dialogue:'), 1)
            self.assertNotIn('！', a + b)

    def test_chat_tools_use_selected_real_bold_font_size_and_shadow(self):
        session = EditSession(width=1280, height=720)
        session.subtitle_style = sub.normalize_style({'font_name':'Source Han Serif SC Bold',
            'font_size_ratio':.06, 'shadow':2, 'outline':1, 'position_y_ratio':.9})
        _, dispatch = build_tools(session)
        dispatch['add_subtitle']({'text':'陈简，我去！','start':0,'end':1})
        seg = session.tt.segments[0]
        self.assertEqual(seg.text, '陈简，我去！')
        with tempfile.TemporaryDirectory() as tmp:
            ass = Path(tmp)/'chat.ass'
            _write_ass_rich([(0,1000000,seg.text,seg.text_style)], str(ass),1280,720)
            text = ass.read_text(encoding='utf-8')
            self.assertIn('Source Han Serif SC,43,', text)
            self.assertIn(r'\pos(640,648)', text)
            self.assertIn('陈简 我去', text)
            self.assertIn(',1.0,2.0,2,', text)
        dispatch['clear']({})
        self.assertEqual(session.subtitle_style['font_name'], 'Source Han Serif SC Bold')


if __name__ == '__main__':
    unittest.main()
