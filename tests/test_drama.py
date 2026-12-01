import tempfile
import unittest
from pathlib import Path

from engine.drama import parse_filename, scan_directory
from engine.subtitle import Cue, Word, words_to_cues, map_cues, validate_cues


class NamingTests(unittest.TestCase):
    def test_equivalent_names(self):
        for name in ['第10集01.mp4', '10集01.MOV', '10 01.mkv', '第１０集０１.mp4', '10-01.mp4', 'EP10_S01.mp4', '第10集 镜头01.mp4']:
            with self.subTest(name=name):
                self.assertEqual(parse_filename(name), (10, 1))

    def test_no_guessed_compact_numbers(self):
        self.assertIsNone(parse_filename('1001.mp4'))
        self.assertIsNone(parse_filename('预告片.mp4'))
        self.assertIsNone(parse_filename('E1001.mp4'))

    def test_separated_shots_with_descriptions(self):
        for name in ['第01集｜镜头01｜门外没有土路.mp4',
                     '第01集 | 镜头01 | 说明.mp4', '01｜01｜说明.mp4',
                     '第０１集｜镜头０１｜说明.MOV', 'E01-001-说明.mp4',
                     'EP01｜S01｜说明.mp4', 'E01S01.mp4']:
            with self.subTest(name=name):
                self.assertEqual(parse_filename(name), (1, 1))

    def test_description_numbers_do_not_change_shot(self):
        for name in ['第02集｜镜头02｜第10集01的回忆.mp4',
                     'E02-002-第10集01的回忆.mp4', '02 02 第10集01的回忆.mp4']:
            with self.subTest(name=name):
                self.assertEqual(parse_filename(name), (2, 2))

    def test_gaps_and_same_shot_in_other_episode_are_not_conflicts(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ['第01集｜镜头01｜说明.mp4', '第01集｜镜头02｜说明.mp4',
                         '第02集｜镜头02｜说明.mp4']:
                (Path(d) / name).touch()
            result = scan_directory(d)
            self.assertEqual(result['total_clips'], 3)
            self.assertEqual(result['unmatched'], [])
            self.assertEqual([e['episode'] for e in result['episodes']], [1, 2])
            self.assertTrue(all(e['ready'] and not e['conflicts'] for e in result['episodes']))
            (Path(d) / '第02集｜镜头02｜另一个版本.mov').touch()
            result = scan_directory(d)
            self.assertFalse(result['episodes'][1]['ready'])
            self.assertEqual(result['episodes'][1]['conflicts'][0]['shot'], 2)
            self.assertEqual(len(result['episodes'][1]['conflicts'][0]['files']), 2)

    def test_numeric_order_and_duplicate_detection(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ['10 10.mp4', '第10集02.mp4', '2集01.mp4', '10集01.mp4', '第10集01.mov', '花絮.mp4', '封面.jpg']:
                (Path(d) / name).touch()
            result = scan_directory(d)
            self.assertEqual([e['episode'] for e in result['episodes']], [2, 10])
            self.assertEqual([c['shot'] for c in result['episodes'][1]['clips']], [1, 1, 2, 10])
            self.assertFalse(result['episodes'][1]['ready'])
            self.assertTrue(result['episodes'][0]['ready'])
            self.assertEqual(len(result['unmatched']), 1)

    def test_mixed_formats_group_by_episode_number(self):
        with tempfile.TemporaryDirectory() as d:
            names = ['75集04.mp4', '第75集05.mp4', '75 06.mp4',
                     '第075集｜镜头07｜说明.mp4', 'EP75_S08.mp4',
                     '第82集04.mp4', '82集02.mp4', '82 03.mp4']
            for name in names:
                (Path(d) / name).touch()
            result = scan_directory(d)
            self.assertEqual([(e['episode'], [c['shot'] for c in e['clips']])
                              for e in result['episodes']], [(75, [4, 5, 6, 7, 8]), (82, [2, 3, 4])])
            self.assertEqual(result['total_clips'], len(names))
            self.assertEqual(result['unmatched'], [])
            self.assertTrue(all(e['ready'] for e in result['episodes']))
            (Path(d) / '第75集04.mov').touch()
            duplicate = scan_directory(d)['episodes'][0]['conflicts']
            self.assertEqual(duplicate, [{'shot': 4, 'files': ['75集04.mp4', '第75集04.mov']}])


class SubtitleTests(unittest.TestCase):
    def test_pause_not_bridged(self):
        words = [Word(100000, 400000, '你好'), Word(450000, 800000, '啊。'), Word(1600000, 2000000, '回来！')]
        cues = words_to_cues(words)
        self.assertEqual([(c.start_us, c.end_us, c.text) for c in cues], [(100000, 800000, '你好啊。'), (1600000, 2000000, '回来！')])

    def test_trim_speed_and_timeline_mapping(self):
        cues = [Cue(1000000, 3000000, '一句话'), Cue(4000000, 5000000, '下一句')]
        mapped = map_cues(cues, source_start_us=2000000, source_duration_us=2000000, timeline_start_us=10000000, speed=2)
        self.assertEqual([(c.start_us,c.end_us) for c in mapped], [(10000000,10500000)])

    def test_reject_bad_manual_times(self):
        for cues in [[Cue(-1,100,'a')],[Cue(5,5,'a')],[Cue(0,20,'a'),Cue(10,30,'b')]]:
            with self.assertRaises(ValueError): validate_cues(cues, 100)


if __name__ == '__main__':
    unittest.main()
