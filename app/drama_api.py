from pathlib import Path
import subprocess
import sys

from fastapi import APIRouter, HTTPException, UploadFile, File
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from engine.transcribe import local_models, recommended_model
from engine.fonts import list_fonts, font_path, import_font, MAX_FONT_BYTES
from engine.dialogue import MAX_BOOK_BYTES


class DirectoryRequest(BaseModel):
    directory: str = Field(min_length=1)
    recursive: bool = False


class JobRequest(BaseModel):
    project_id: str
    episodes: list[int] | None = None
    options: dict = Field(default_factory=dict)


class CueRow(BaseModel):
    start_us: int = Field(ge=0)
    end_us: int = Field(gt=0)
    text: str = Field(min_length=1, max_length=500)
    confidence: float | None = None


class SubtitleRequest(BaseModel):
    cues: list[CueRow]
    style: dict | None = None


class FrameRequest(BaseModel):
    time_us: int = Field(default=0, ge=0)
    text: str = Field(default='', max_length=500)
    style: dict | None = None
    canvas: str = 'source'


class ProjectFrameRequest(FrameRequest):
    episode: int


def create_router(manager):
    router = APIRouter(prefix="/api/drama")

    def call(fn, *args, **kwargs):
        try: return fn(*args, **kwargs)
        except KeyError as exc: raise HTTPException(404, str(exc)) from exc
        except (ValueError, OSError, RuntimeError, TypeError, subprocess.TimeoutExpired) as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.get("/models")
    def models():
        return {"models": local_models(), "device": "cpu", "recommended": recommended_model(), "ui_version": 8}

    @router.get('/dialogue-books')
    def dialogue_books():
        return {'books': manager.dialogue_books.list()}

    @router.post('/dialogue-books/import')
    async def import_dialogue_book(file: UploadFile = File(...)):
        try:
            data = await file.read(MAX_BOOK_BYTES + 1)
            return call(manager.dialogue_books.import_file, file.filename, data)
        finally:
            await file.close()

    @router.get('/dialogue-books/{book_id}')
    def dialogue_book(book_id: str, episode: int | None = None):
        book = call(manager.dialogue_books.get, book_id)
        number = str(episode) if episode is not None else next(iter(book['episodes']))
        rows = book['episodes'].get(number, book['episodes'].get('*', []))
        return {**manager.dialogue_books.summary(book), 'preview_episode': number,
                'preview': rows[:10], 'preview_total': len(rows)}

    @router.get('/fonts')
    def fonts():
        return {'fonts': list_fonts()}

    @router.get('/fonts/{font_id}/file')
    def font_file(font_id: str):
        path = call(font_path, font_id)
        return FileResponse(path, media_type='font/otf' if path.suffix == '.otf' else 'font/ttf',
                            headers={'Cache-Control': 'public, max-age=86400'})

    @router.post('/fonts/import')
    async def upload_font(file: UploadFile = File(...)):
        try:
            data = await file.read(MAX_FONT_BYTES + 1)
            return call(import_font, file.filename, data)
        finally:
            await file.close()

    @router.post("/choose-folder")
    def choose_folder():
        code = ("import tkinter as t; from tkinter import filedialog; "
                "r=t.Tk(); r.withdraw(); r.attributes('-topmost', True); "
                "p=filedialog.askdirectory(title='选择文件夹',parent=r); "
                "print(p); r.destroy()")
        try:
            result = subprocess.run([sys.executable, "-X", "utf8", "-c", code], capture_output=True,
                                    encoding="utf-8", timeout=180,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode:
                raise RuntimeError("文件夹选择器不可用，请粘贴路径")
            return {"directory": result.stdout.strip()}
        except (subprocess.TimeoutExpired, RuntimeError) as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.get("/projects")
    def projects():
        return {"projects": manager.projects()}

    @router.post("/projects")
    def register(data: DirectoryRequest):
        return call(manager.register, data.directory, data.recursive)

    @router.get("/projects/{pid}")
    def project(pid: str):
        return call(manager.refresh_project, pid)

    @router.post('/projects/{pid}/preview-frame')
    def project_frame(pid: str, data: ProjectFrameRequest):
        return Response(call(manager.project_frame, pid, data.episode, data.model_dump(exclude={'episode'})),
                        media_type='image/jpeg', headers={'Cache-Control': 'no-store'})

    @router.get("/jobs")
    def jobs():
        return {"jobs": manager.list()}

    @router.post("/jobs")
    def create_job(data: JobRequest):
        return call(manager.create, data.project_id, data.episodes, data.options)

    @router.get("/jobs/{jid}")
    def get_job(jid: str):
        return call(manager.get, jid)

    @router.delete('/jobs/{jid}')
    def remove_job(jid: str):
        return call(manager.remove, jid)

    @router.post('/jobs/{jid}/restore')
    def restore_job(jid: str):
        return call(manager.restore, jid)

    @router.post("/jobs/{jid}/cancel")
    def cancel(jid: str):
        return call(manager.cancel, jid)

    @router.post("/jobs/{jid}/resume")
    def resume(jid: str):
        return call(manager.resume, jid)

    @router.get("/jobs/{jid}/episodes/{episode}/subtitles")
    def subtitles(jid: str, episode: int):
        return call(manager.subtitles, jid, episode)

    @router.put("/jobs/{jid}/episodes/{episode}/subtitles")
    def edit(jid: str, episode: int, data: SubtitleRequest):
        return call(manager.edit_subtitles, jid, episode, [c.model_dump() for c in data.cues], data.style)

    @router.post('/jobs/{jid}/episodes/{episode}/preview-frame')
    def preview_frame(jid: str, episode: int, data: FrameRequest):
        return Response(call(manager.preview_frame, jid, episode, data.model_dump()),
                        media_type='image/jpeg', headers={'Cache-Control': 'no-store'})

    @router.get('/jobs/{jid}/episodes/{episode}/preview-video')
    def preview_video(jid: str, episode: int):
        return FileResponse(call(manager.preview_video, jid, episode), media_type='video/mp4')

    @router.post("/jobs/{jid}/episodes/{episode}/render")
    def render(jid: str, episode: int):
        return call(manager.resume, jid, episode)

    @router.get("/jobs/{jid}/episodes/{episode}/file/{kind}")
    def file(jid: str, episode: int, kind: str):
        extensions = {"video": ".mp4", "srt": ".srt", "ass": ".ass", "timeline": ".timeline.json"}
        if kind not in extensions:
            raise HTTPException(404, "文件类型不存在")
        path = call(manager.result_file, jid, episode, kind)
        if not path.is_file():
            raise HTTPException(404, "本集尚未导出")
        return FileResponse(path, media_type="video/mp4" if kind == "video" else None,
                            filename=path.name, content_disposition_type="inline" if kind == "video" else "attachment")

    return router
