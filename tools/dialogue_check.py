"""隔离验收台词本导入、网页复核和真实渲染；不请求外部聊天 API。"""
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
import json
import socket
import subprocess
import sys
import threading
import time

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
import uvicorn
from app.drama_jobs import DramaManager
from app.drama_api import create_router
from engine.subtitle import Cue
from engine import ffmpeg_tools as ff
from browser_support import node_binary
from make_demo import make_clip


def main():
    root = BASE / 'test_out' / ('dialogue_' + time.strftime('%Y%m%d_%H%M%S'))
    source = root / '素材'
    source.mkdir(parents=True)
    make_clip(source / '第01集01.mp4', duration=3)
    manager = DramaManager(root / 'data')
    app = FastAPI()
    app.include_router(create_router(manager))
    app.mount('/static', StaticFiles(directory=BASE / 'app/web'), name='static')

    @app.get('/', response_class=HTMLResponse)
    def index():
        return (BASE / 'app/web/index.html').read_text(encoding='utf-8')

    @app.get('/api/media')
    def media():
        return {'files': []}

    @app.get('/api/conversations')
    def conversations():
        return {'conversations': []}

    try:
        with ExitStack() as stack:
            stack.enter_context(patch('app.drama_jobs._resolve_model'))
            stack.enter_context(patch('engine.drama_render.tr.transcribe', return_value=[
                Cue(100000, 1800000, '小鱼，你出来看一下。', .9), Cue(2000000, 2800000, '另外一段不相关的话', .9)]))
            sock = stack.enter_context(socket.socket())
            sock.bind(('127.0.0.1', 0))
            url = f'http://127.0.0.1:{sock.getsockname()[1]}'
            server = uvicorn.Server(uvicorn.Config(app, log_level='error'))
            thread = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
            thread.start()
            def stop():
                server.should_exit = True
                thread.join(timeout=10)
            stack.callback(stop)
            deadline = time.monotonic() + 10
            while not server.started:
                if time.monotonic() > deadline:
                    raise TimeoutError('Test server did not start')
                time.sleep(.05)
            subprocess.run([node_binary(), str(BASE / 'tools/dialogue_check.cjs'), url, str(source), str(root)], check=True, timeout=180)
        job = manager.list()[0]
        assert job['status'] == 'completed', job
        result = job['episodes'][0]['result']
        srt = Path(result['srt']).read_text(encoding='utf-8')
        assert '手动确认' in srt and '00:00:00,100 --> 00:00:01,800' in srt, srt
        info = ff.probe(result['video'])
        assert info['has_video'] and info['has_audio']
        decoded = subprocess.run([ff.ffmpeg_bin(), '-v', 'error', '-i', result['video'], '-f', 'null', '-'], capture_output=True)
        assert decoded.returncode == 0, decoded.stderr
        (root / 'verification.json').write_text(json.dumps({'ok': True, 'result': result, 'probe': info}, ensure_ascii=False, indent=2), encoding='utf-8')
        print('DIALOGUE_BROWSER_AND_RENDER_OK', root)
    finally:
        manager.close()


if __name__ == '__main__':
    main()
