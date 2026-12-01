"""隔离验收：受控兼容API → 真实agent工具 → 真实剪辑导出；不调用外部模型。"""
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
import json
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
import uvicorn
from app import server as backend
from app.drama_jobs import DramaManager
from app.drama_api import create_router
from engine import ffmpeg_tools as ff
from engine.drama_render import save_json
from browser_support import node_binary
from make_demo import make_clip


def main():
    root = BASE / 'test_out' / ('conversation_' + time.strftime('%Y%m%d_%H%M%S'))
    source = root / '素材'; source.mkdir(parents=True)
    output = root / '指定输出'; output.mkdir()
    screenshots = BASE / 'probe_frames/conversation'; screenshots.mkdir(parents=True, exist_ok=True)
    clip = make_clip(source / '第01集01.mp4', duration=2)
    for number in (2, 3):
        shutil.copy2(clip, source / f'第{number:02}集01.mp4')
    manager = DramaManager(root / 'data'); calls = []; sessions = {}
    app = FastAPI(); app.include_router(create_router(manager))
    app.mount('/static', StaticFiles(directory=BASE / 'app/web'), name='static')

    @app.get('/', response_class=HTMLResponse)
    def index(): return (BASE / 'app/web/index.html').read_text(encoding='utf-8')

    @app.get('/api/media')
    def media(): return {'files': []}

    app.post('/api/session')(backend.create_session)
    app.post('/api/chat')(backend.chat)
    app.get('/api/session/{sid}/output')(backend.session_output)
    app.get('/api/conversations')(backend.list_conversations)
    app.get('/api/conversations/{sid}')(backend.get_conversation)

    @app.post('/mock/reset-connections')
    def reset_connections():
        assert not backend._busy
        for agent in sessions.values():
            agent.client.close()
        sessions.clear()
        return {'ok': True}

    @app.post('/mock/v1/chat/completions')
    async def completion(request: Request):
        body = await request.json(); messages = body['messages']
        calls.append({'messages': messages, 'model': body['model']})
        assert body['model'] == 'test-editor'
        assert request.headers.get('authorization') == 'Bearer local-test-secret'
        latest = max(i for i, m in enumerate(messages) if m['role'] == 'user')
        user = messages[latest]['content']; tail = messages[latest + 1:]
        tool_names = [tc['function']['name'] for m in tail for tc in m.get('tool_calls', [])]
        reply, invocations = '', []
        if '接口错误' in user:
            return JSONResponse({'error': {'message': '受控测试：API Key 无效 local-test-secret', 'type': 'authentication_error'}}, status_code=401)
        if '独立会话' in user:
            assert not any(m['role'] == 'user' for m in messages[1:latest]), 'New window inherited history'
            reply = '这是独立窗口的第一条消息。'
        elif '恢复时间线' in user:
            assert any('预告' in m.get('content', '') for m in messages[1:latest] if m['role'] == 'user')
            if not tool_names:
                invocations = [('get_status', {}), ('get_batch_status', {})]
            else:
                status, job = [json.loads(m['content']) for m in tail if m['role'] == 'tool']
                assert status['video_clips'] == 1 and status['duration_sec'] == 1
                assert status['canvas'] == '1920x1080'
                assert job['status'] == 'completed', job
                reply = '已恢复旧时间线和任务。'
        elif '预告' in user:
            if not tool_names: invocations = [('list_media', {})]
            elif 'add_clip' not in tool_names:
                invocations = [('clear', {}), ('set_canvas', {'ratio': '16:9'}),
                               ('add_clip', {'path': '第01集01.mp4', 'duration': 1, 'chroma': False})]
            elif 'render' not in tool_names: invocations = [('render', {'output': '对话预告.mp4'})]
            else:
                rendered = json.loads(next(m['content'] for m in reversed(tail) if m['role'] == 'tool'))
                assert rendered['ok'], rendered
                reply = '预告已经导出，保留原声，不加字幕。'
        elif '完成了吗' in user:
            assert any('所选集数' in m.get('content', '') for m in messages[:latest] if m['role'] == 'user'), 'Lost prior conversation'
            assert '"canvas": "16:9"' in messages[0]['content'], 'Lost updated settings'
            if not tool_names: invocations = [('get_batch_status', {})]
            else:
                result = json.loads(next(m['content'] for m in reversed(tail) if m['role'] == 'tool'))
                assert result['status'] == 'completed', result
                reply = '刚才所选集数的任务已完成，可以查看成片。'
        else:
            assert '"selected_episodes": [1, 3]' in messages[0]['content'], 'Lost checked episodes'
            if not tool_names: invocations = [('scan_episodes', {})]
            elif 'process_episodes' not in tool_names:
                scan = json.loads(next(m['content'] for m in reversed(tail) if m['role'] == 'tool'))
                assert scan['selected_episodes'] == [1, 3]
                invocations = [('process_episodes', {'subtitles': False, 'title': '对话剪辑验收'})]
            else: reply = '已提交所选集数的剪辑任务，保留原声、不加字幕，进度会显示在对话中。'
        tool_calls = [{'id': 'call_' + uuid.uuid4().hex[:12], 'type': 'function',
                       'function': {'name': name, 'arguments': json.dumps(args, ensure_ascii=False)}} for name, args in invocations]
        return {'id': 'test-completion', 'object': 'chat.completion', 'created': int(time.time()), 'model': body['model'],
                'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': reply, 'tool_calls': tool_calls or None},
                             'finish_reason': 'tool_calls' if tool_calls else 'stop'}]}

    try:
        with ExitStack() as stack:
            stack.enter_context(patch.object(backend, 'manager', manager))
            stack.enter_context(patch.object(backend, '_sessions', sessions))
            stack.enter_context(patch.object(backend, '_busy', set()))
            sock = stack.enter_context(socket.socket()); sock.bind(('127.0.0.1', 0))
            url = f'http://127.0.0.1:{sock.getsockname()[1]}'
            service = uvicorn.Server(uvicorn.Config(app, log_level='error'))
            thread = threading.Thread(target=service.run, kwargs={'sockets': [sock]}, daemon=True); thread.start()
            def stop(): service.should_exit = True; thread.join(timeout=10)
            stack.callback(stop)
            deadline = time.monotonic() + 10
            while not service.started:
                if time.monotonic() > deadline: raise TimeoutError('Test service did not start')
                time.sleep(.05)
            subprocess.run([node_binary(), str(BASE / 'tools/conversation_check.cjs'), url, str(source), str(output), str(screenshots)], check=True, timeout=240)
            jobs = manager.list(); assert len(jobs) == 1 and jobs[0]['status'] == 'completed', jobs
            assert jobs[0]['options']['subtitles'] is False
            assert [e['episode'] for e in jobs[0]['episodes']] == [1, 3]
            batch = [Path(e['result']['video']) for e in jobs[0]['episodes']]
            assert all(video.is_relative_to(output) for video in batch)
            generic = output / '对话预告.mp4'; assert generic.is_file()
            info = ff.probe(str(generic)); assert info['has_audio'] and info['duration_us'] < 1500000
            assert (info['width'], info['height']) == (1920, 1080)
            stored = list((manager.root/'conversations').glob('*.json'))
            assert len(stored) == 2, 'Expected exactly two independent persisted conversations'
            assert all('local-test-secret' not in p.read_text(encoding='utf-8') for p in stored)
            for file in (*batch, generic):
                decode = subprocess.run([ff.ffmpeg_bin(), '-v', 'error', '-i', str(file), '-f', 'null', '-'], capture_output=True)
                assert decode.returncode == 0, decode.stderr
            save_json(root / 'verification.json', {'ok': True, 'provider': 'controlled local OpenAI-compatible fixture',
                'external_model_called': False, 'http_model_requests': len(calls), 'stored_conversations': len(stored),
                'batch_job': jobs[0], 'generic_output': str(generic), 'generic_probe': info,
                'checks': ['conversation default', 'API configuration', 'HTTP tool calls', 'directory scan',
                           'settings never submit a job', 'selected episodes 1 and 3 only', 'real batch export without subtitles', 'live job cards', 'multi-turn history', 'settings update',
                           'generic timeline trim/render', 'chosen output folder', 'video Range playback', 'API error recovery',
                           'separate new window', 'history after reload', 'resume from disk without prior memory', 'output playback after disconnect', 'API key excluded from session files']})
            print('CONVERSATION_PIPELINE_OK', root, flush=True)
    finally:
        for agent in sessions.values(): agent.client.close()
        manager.close()


if __name__ == '__main__': main()
