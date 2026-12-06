"""本地网页：短剧批量工作台与 AI 对话。"""
from __future__ import annotations
import json
import os
from pathlib import Path
import queue
import threading
import uuid
import sys
import time
import webbrowser
from contextlib import asynccontextmanager
from urllib.parse import urlparse

from fastapi import FastAPI, Request, UploadFile, File, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
import uvicorn

from engine.agent import EditorAgent
from engine.drama_tools import build_drama_tools
from engine import ffmpeg_tools as ff
from app.drama_jobs import DramaManager
from app.drama_api import create_router
from app import conversations

BASE = Path(__file__).resolve().parent.parent
WEB, UPLOADS, OUTPUTS = BASE / "app/web", BASE / "app/uploads", BASE / "test_out"
UPLOADS.mkdir(parents=True, exist_ok=True)
OUTPUTS.mkdir(parents=True, exist_ok=True)
manager = DramaManager(BASE / "app/data")
_sessions = {}
_busy = set()
_session_lock = threading.Lock()


@asynccontextmanager
async def lifespan(app):
    yield
    manager.close()


app = FastAPI(title="分镜 · AI 剪辑工作台", lifespan=lifespan)
app.include_router(create_router(manager))


@app.middleware("http")
async def local_origin(request: Request, call_next):
    origin = request.headers.get("origin")
    if request.method not in {"GET", "HEAD", "OPTIONS"} and origin:
        if urlparse(origin).netloc != request.headers.get("host"):
            return JSONResponse({"detail": "仅允许当前本地页面发起操作"}, status_code=403)
    return await call_next(request)


@app.get("/", response_class=HTMLResponse)
def index():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    custom = []
    for name, selector in [('wallpaper.png', ':root'), ('wallpaper-light.png', ':root[data-theme=light]')]:
        if (WEB / name).is_file():
            custom.append(f"{selector}{{--wallpaper:url('/static/{name}')}}")
    return html.replace('</head>', '<style>' + ''.join(custom) + '</style></head>') if custom else html


@app.get("/api/health")
def health():
    with _session_lock:
        return {"app": "fenjing", "status": "ok", "active_conversations": len(_busy), "root": str(BASE)}


class SessionRequest(BaseModel):
    base_url: str
    api_key: str = ""
    model: str
    project_id: str | None = None
    options: dict = Field(default_factory=dict)
    resume_id: str | None = None


def _read_conversation(sid):
    try:
        return conversations.read(manager.root, sid)
    except KeyError as exc:
        raise HTTPException(404, '会话不存在') from exc


def _configure(agent, project_id, options):
    directory, extras = str(UPLOADS), None
    if project_id:
        directory = manager.project(project_id)['directory']
        extras = build_drama_tools(manager, project_id, options, agent.batch_state)
    agent.set_context(directory, extras, options)
    book_id = options.get('dialogue_book_id')
    agent.session.dialogue_book = manager.dialogue_books.get(book_id) if book_id and options.get('dialogue_correction', True) else None


@app.get('/api/conversations')
def list_conversations():
    return {'conversations': conversations.recent(manager.root)}


@app.get('/api/conversations/{sid}')
def get_conversation(sid: str):
    with _session_lock:
        record = _read_conversation(sid)
        busy, connected = sid in _busy, sid in _sessions
    return {**conversations.summary(record), 'project_id': record['project_id'],
            'options': record['options'], 'media_refs': record['media_refs'],
            'messages': record['messages'], 'busy': busy, 'connected': connected,
            'interrupted': record['pending'] and not busy}


@app.post("/api/session")
def create_session(data: SessionRequest):
    if urlparse(data.base_url).scheme not in {"http", "https"}:
        raise HTTPException(400, "API 地址应以 http 或 https 开头")
    sid = data.resume_id if data.resume_id is not None else uuid.uuid4().hex[:16]
    with _session_lock:
        if sid in _busy:
            raise HTTPException(409, '当前会话仍在执行，请等待这一轮结束')
        record = (_read_conversation(sid) if data.resume_id is not None else
                  conversations.create(sid, data.project_id, data.options))
        agent = EditorAgent(data.base_url, data.api_key, data.model)
        try:
            agent.restore(record['agent'])
            _configure(agent, data.project_id, data.options)
            if data.resume_id is None:
                conversations.save(manager.root, record)
        except (KeyError, ValueError, TypeError) as exc:
            agent.client.close()
            raise HTTPException(400, str(exc)) from exc
        except OSError as exc:
            agent.client.close()
            raise HTTPException(500, '无法保存本机会话，请检查磁盘空间和写入权限') from exc
        previous = _sessions.get(sid)
        _sessions[sid] = agent
        if previous:
            previous.client.close()
    return {"session_id": sid}


class ChatRequest(BaseModel):
    session_id: str
    text: str = Field(min_length=1, max_length=20000)
    media_refs: list[str] = Field(default_factory=list)
    project_id: str | None = None
    options: dict | None = None


@app.post("/api/chat")
def chat(data: ChatRequest):
    sid = data.session_id
    with _session_lock:
        if sid in _busy:
            raise HTTPException(409, "当前会话仍在处理上一条指令")
        agent = _sessions.get(sid)
        if not agent:
            _read_conversation(sid)
            raise HTTPException(409, '请重新配置 API，再继续这条会话')
        _busy.add(sid)
    try:
        if data.options is not None:
            _configure(agent, data.project_id, data.options)
        try:
            record = conversations.read(manager.root, sid)
        except KeyError:
            record = None  # 兼容仅在内存注册的旧调用
        if record is not None:
            if not record['messages']:
                record['title'] = ' '.join(data.text.split())[:56] or '新对话'
            if record['pending']:
                record['messages'].append({'type': 'notice', 'text': '上一轮执行中断，请在任务中心核对是否已创建任务。'})
            if data.options is not None:
                record.update(project_id=data.project_id, options=conversations.editing_settings(data.options))
            record.update(media_refs=data.media_refs, pending=True, updated=time.time())
            record['messages'].append({'type': 'user', 'text': data.text})
            conversations.save(manager.root, record)
    except (KeyError, ValueError, OSError) as exc:
        with _session_lock:
            _busy.discard(sid)
        detail = '无法存取本机会话，请检查磁盘空间和写入权限' if isinstance(exc, OSError) else str(exc)
        raise HTTPException(500 if isinstance(exc, OSError) else 400, detail) from exc
    events = queue.Queue()

    def emit(event):
        if record is not None and event['type'] in {'tool', 'tool_result'}:
            record['messages'].append(event)
        events.put(event)

    def work():
        try:
            refs = [str(UPLOADS / name) if Path(name).name == name and (UPLOADS / name).is_file() else name
                    for name in data.media_refs]
            result = agent.chat(data.text, refs, emit)
            terminal = {"type": "complete", "reply": result["reply"], "rendered": result.get("rendered"),
                        "video_url": f'/api/session/{sid}/output?version={agent.last_render_id}' if result.get('rendered') and getattr(agent, 'last_render', None) else None,
                        "status": agent.session.summary()}
        except Exception as exc:
            error = str(exc)
            key = getattr(getattr(agent, 'client', None), 'api_key', None)
            if key and key != 'sk-none':
                error = error.replace(key, '[已隐藏]')
            terminal = {"type": "error", "error": error}
        with _session_lock:
            try:
                if record is not None:
                    record['messages'].append(terminal)
                    record.update(agent=agent.snapshot(), pending=False, updated=time.time())
                    conversations.save(manager.root, record)
            except (OSError, ValueError, TypeError):
                events.put({'type': 'notice', 'text': '本轮执行结果未能写入会话历史，请核对磁盘和任务进度。'})
            finally:
                _busy.discard(sid)
                events.put(terminal)
                events.put(None)

    threading.Thread(target=work, daemon=True).start()

    def gen():
        while True:
            try:
                ev = events.get(timeout=10)
            except queue.Empty:
                yield ": heartbeat\n\n"
                continue
            if ev is None:
                break
            yield "data: " + json.dumps(ev, ensure_ascii=False) + "\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/upload")
async def upload(file: UploadFile = File(...)):
    name = (file.filename or "media").replace("\\", "/").split("/")[-1]
    if name in {"", ".", ".."}:
        raise HTTPException(400, "无效文件名")
    stem, suffix = os.path.splitext(name)
    target = UPLOADS / name
    while True:
        try:
            handle = target.open("xb")
            break
        except FileExistsError:
            target = UPLOADS / f"{stem}_{uuid.uuid4().hex[:6]}{suffix}"
    try:
        with handle:
            while chunk := await file.read(1 << 20):
                handle.write(chunk)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return {"name": target.name, "path": str(target)}


@app.get("/api/media")
def media():
    return {"files": sorted(p.name for p in UPLOADS.iterdir() if p.is_file()
            and p.suffix.lower() in {".mp4", ".mov", ".mkv", ".avi", ".webm", ".mp3", ".wav", ".m4a", ".png", ".jpg"})}


@app.get("/api/preview/{name}")
def preview(name: str):
    if Path(name).name != name or "\\" in name:
        raise HTTPException(400, "无效文件名")
    for root in (OUTPUTS, UPLOADS):
        path = root / name
        if path.is_file() and path.resolve().is_relative_to(root.resolve()):
            return FileResponse(path, media_type="video/mp4")
    raise HTTPException(404, "成片不存在")


@app.get("/api/status/{sid}")
def status(sid: str):
    if sid not in _sessions:
        raise HTTPException(404, "会话不存在")
    return _sessions[sid].session.summary()


@app.get('/api/session/{sid}/output')
def session_output(sid: str, version: str | None = None):
    agent = _sessions.get(sid)
    if agent:
        path = agent.render_outputs.get(version) if version else agent.last_render
    else:
        snapshot = _read_conversation(sid)['agent'] or {}
        path = snapshot.get('render_outputs', {}).get(version) if version else snapshot.get('last_render')
    if not path or not Path(path).is_file():
        raise HTTPException(404, '当前会话尚未生成成片')
    return FileResponse(path, media_type='video/mp4', filename=Path(path).name)


app.mount("/static", StaticFiles(directory=WEB), name="static")


def main():
    port = int(os.environ.get('FENJING_PORT', '8765'))
    url = f'http://127.0.0.1:{port}/'
    print(f'分镜 · AI 剪辑工作台  {url}', flush=True)
    if '--open' in sys.argv and not os.environ.get('FENJING_NO_BROWSER'):
        import urllib.request
        try:
            with urllib.request.urlopen(url + 'api/health', timeout=.5) as response:
                if json.load(response).get('root') == str(BASE):
                    webbrowser.open(url)
                    return
        except (OSError, ValueError):
            pass
        def open_when_ready():
            import urllib.request
            for _ in range(60):
                try:
                    with urllib.request.urlopen(url + 'api/health', timeout=.5) as response:
                        if json.load(response).get('root') == str(BASE):
                            webbrowser.open(url)
                            return
                except (OSError, ValueError):
                    pass
                time.sleep(.25)
        threading.Thread(target=open_when_ready, daemon=True).start()
    uvicorn.run(app, host='127.0.0.1', port=port, log_level='warning')


if __name__ == "__main__":
    main()
