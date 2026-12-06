"""用提供的短视频验证普通时间线、分集字幕与配乐，结果放入独立 test_out 子目录。"""
from pathlib import Path
from unittest.mock import patch
import argparse
import json
import shutil
import sys
import time
import uuid

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from app.drama_jobs import DramaManager
from engine.agent_tools import EditSession, build_tools
from engine import ffmpeg_tools as ff, transcribe as tr
from engine.subtitle import validate_cues


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('media', type=Path, help='建议提供 5–15 秒含清晰对白的视频')
    parser.add_argument('--model', default='small')
    args = parser.parse_args()
    media = args.media.resolve(strict=True)
    info = ff.probe(str(media))
    if not info['has_video'] or not info['has_audio']:
        parser.error('请提供同时有画面与声音的视频')
    root = BASE / 'test_out' / ('subtitle_pipeline_' + time.strftime('%Y%m%d_%H%M%S') + '_' + uuid.uuid4().hex[:6])
    source, bgm = root / '素材', root / '配乐'
    source.mkdir(parents=True)
    bgm.mkdir()
    clip = source / '第01集01.mp4'
    shutil.copy2(media, clip)
    music = bgm / '验证配乐.wav'
    ff.run([ff.ffmpeg_bin(), '-y', '-f', 'lavfi', '-i', 'sine=frequency=220:duration=3', str(music)])
    manager = DramaManager(root / 'data')
    real_transcribe = tr.transcribe
    def isolated_transcribe(path, **kwargs):
        kwargs['cache_dir'] = root / 'data' / 'asr-cache'
        return real_transcribe(path, **kwargs)
    try:
        with patch('av.open', side_effect=TypeError("open() got an unexpected keyword argument 'metadata_errors'")) as av_open, \
             patch('engine.transcribe.transcribe', side_effect=isolated_transcribe):
            session = EditSession()
            session.media_dir = str(source)
            session.output_dir = str(root / '普通导出')
            Path(session.output_dir).mkdir()
            session.subtitle_options = {'model': args.model, 'language': 'zh'}
            _, tools = build_tools(session)
            tools['add_clip']({'path': clip.name})
            response = json.loads(tools['auto_subtitle_from']({'path': clip.name}))
            assert response['ok'] and session.tt.segments, response
            tools['set_bgm']({'path': str(music), 'volume': .15})
            ordinary = json.loads(tools['render']({'output': '普通字幕配乐.mp4'}))
            assert ordinary['ok'], ordinary
            print('ORDINARY_SUBTITLE_BGM_OK', ordinary['video_path'], flush=True)
            project = manager.register(str(source))
            job = manager.create(project['id'], [1], {'model': args.model, 'canvas': 'test', 'bgm_dir': str(bgm)})
            deadline = time.monotonic() + 180
            while job['status'] in {'queued', 'running', 'cancelling'}:
                if time.monotonic() > deadline:
                    raise TimeoutError('分集验证超时，请查看验证目录中的 job.json')
                time.sleep(.2)
                job = manager.get(job['id'])
            assert job['status'] == 'completed', job
            data = manager.subtitles(job['id'], 1)
            validate_cues([tr.Cue(**cue) for cue in data['cues']], data['duration_us'])
            result = job['episodes'][0]['result']
            assert result['subtitle_count'] > 0 and result['bgm'], result
            for video in (ordinary['video_path'], result['video']):
                checked = ff.probe(video)
                assert checked['has_audio'] and checked['has_video'], checked
                ff.run([ff.ffmpeg_bin(), '-v', 'error', '-i', video, '-f', 'null', '-'])
            av_open.assert_not_called()
            (root / 'verification.json').write_text(json.dumps({'ok': True, 'ordinary': ordinary, 'batch': result,
                'pyav_open_calls': av_open.call_count}, ensure_ascii=False, indent=2), encoding='utf-8')
            print('BATCH_SUBTITLE_BGM_OK', result['video'], flush=True)
            print('SUBTITLE_PIPELINES_OK', root, flush=True)
    finally:
        manager.close()


if __name__ == '__main__':
    main()
