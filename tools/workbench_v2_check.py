"""在独立端口和测试数据下验证第二版：真实导出、字幕样式、任务删除恢复与网页。"""
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
import json
import socket
import subprocess
import sys
import threading
import time

BASE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BASE))
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
import uvicorn
from app.drama_jobs import DramaManager
from app.drama_api import create_router
from engine.drama_render import save_json
from engine import ffmpeg_tools as ff
from engine.subtitle import Cue
from browser_support import node_binary
from make_demo import make_clip


def main():
    run=BASE/'test_out'/('workbench_v2_'+time.strftime('%Y%m%d_%H%M%S'))
    source=run/'素材';source.mkdir(parents=True)
    output=run/'指定输出文件夹';output.mkdir()
    out=BASE/'probe_frames/workbench-v2';out.mkdir(parents=True,exist_ok=True)
    make_clip(source/'第01集｜镜头01｜字幕验收.mp4')
    manager=DramaManager(run/'data')
    try:
        app=FastAPI();app.include_router(create_router(manager))
        app.mount('/static',StaticFiles(directory=BASE/'app/web'),name='static')

        @app.get('/',response_class=HTMLResponse)
        def index():return(BASE/'app/web/index.html').read_text(encoding='utf-8')

        @app.get('/api/media')
        def media():return {'files':[]}

        with ExitStack() as stack:
            # 用固定台词验收页面与渲染链路，不依赖识别模型对样例的偶然输出。
            stack.enter_context(patch('app.drama_jobs._resolve_model'))
            stack.enter_context(patch('engine.drama_render.tr.transcribe', return_value=[Cue(200000, 2500000, '你好，欢迎。')]))
            sock=stack.enter_context(socket.socket());sock.bind(('127.0.0.1',0))
            url=f'http://127.0.0.1:{sock.getsockname()[1]}'
            server=uvicorn.Server(uvicorn.Config(app,log_level='error'))
            thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True);thread.start()
            def stop():server.should_exit=True;thread.join(timeout=10)
            stack.callback(stop)
            deadline=time.monotonic()+10
            while not server.started:
                if time.monotonic()>deadline:raise TimeoutError('Test server did not start')
                time.sleep(.05)
            result=subprocess.run([node_binary(),str(BASE/'tools/workbench_v2_check.cjs'),url,str(source),str(output),str(out)],timeout=300)
            if result.returncode:raise RuntimeError('Browser check failed')
        job=manager.list()[0]
        entry=job['episodes'][0]
        result=entry['result']
        assert job['status']=='completed',job
        assert Path(result['video']).is_relative_to(output)
        assert result['subtitle_style']['position_y_ratio']==.68
        assert result['subtitle_style']['font_size_ratio']==.18
        assert result['rendered_revision']>=1
        ass=Path(result['ass']).read_text(encoding='utf-8')
        assert r'\pos(352,326)' in ass,ass
        assert '陈简 我去' in ass
        assert 'ZCOOL KuaiLe,86,' in ass
        assert result['subtitle_style']['outline_color']=='#302840'
        info=ff.probe(result['video'])
        assert info['has_audio'] and info['has_video']
        decoded=subprocess.run([ff.ffmpeg_bin(),'-v','error','-i',result['video'],'-f','null','-'],capture_output=True)
        assert decoded.returncode==0,decoded.stderr
        save_json(run/'verification.json',{'ok':True,'job':job,'probe':info})
        print('WORKBENCH_V2_OK',str(run),flush=True)
    finally:manager.close()


if __name__=='__main__':main()
