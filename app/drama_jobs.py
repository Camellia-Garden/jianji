"""短剧目录注册、持久化任务和单工作线程。"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
import copy
import json
import math
import os
import re
import threading
import time
import uuid

from engine.drama import scan_directory
from engine.drama_render import Cancelled, prepare_episode, render_episode, save_json, choose_bgm
from engine.subtitle import Cue, validate_cues, write_srt, normalize_style
from engine.transcribe import _resolve_model, recommended_model, parse_corrections
from engine.drama_export import output_folder, publish
from engine import drama_preview
from app.dialogue_books import DialogueBooks


class DramaManager:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.dialogue_books = DialogueBooks(self.root)
        self.lock = threading.RLock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="drama")
        self.jobs, self.active, self.cancel_flags = {}, set(), {}
        for path in (self.root / "jobs").glob("*/job.json"):
            try:
                job = json.loads(path.read_text(encoding="utf-8"))
                if job["status"] in {"running", "queued", "cancelling"}:
                    job["status"] = "interrupted"
                    job["message"] = "上次服务中断，可继续处理"
                    save_json(path, job)
                self.jobs[job["id"]] = job
            except (ValueError, KeyError):
                continue

    @staticmethod
    def _id(value):
        if not re.fullmatch(r"[a-f0-9]{16}", value):
            raise ValueError("无效标识")
        return value

    def _folder(self, jid):
        return self.root / "jobs" / self._id(jid)

    def register(self, directory, recursive=False):
        scan = scan_directory(directory, recursive)
        pid = uuid.uuid4().hex[:16]
        project = {"id": pid, "created": time.time(), **scan,
                   "subtitle_vocabulary": self.vocabulary(scan['directory'])}
        save_json(self.root / "projects" / f"{pid}.json", project)
        return project

    def vocabulary(self, directory):
        """读取本机明确配置的目录词表；不会把一部剧的人名用于其他素材。"""
        path = self.root / 'subtitle_vocabularies.json'
        if not path.is_file():
            return {}
        profiles = json.loads(path.read_text(encoding='utf-8'))
        key = os.path.normcase(str(Path(directory).resolve()))
        for source, values in profiles.items():
            if os.path.normcase(str(Path(source).resolve())) == key:
                parse_corrections(values.get('corrections', ''))
                return {name: values.get(name, '') for name in ('glossary', 'corrections')}
        return {}

    def projects(self):
        result = []
        for p in (self.root / "projects").glob("*.json"):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                result.append({"id": data["id"], "directory": data["directory"], "created": data["created"],
                               "episodes": len(data["episodes"]), "total_clips": data["total_clips"]})
            except (ValueError, KeyError):
                continue
        return sorted(result, key=lambda d: d["created"], reverse=True)[:30]

    def project(self, pid):
        with self.lock:
            path = self.root / "projects" / f"{self._id(pid)}.json"
            if not path.is_file():
                raise KeyError("素材目录记录不存在，请重新扫描")
            return json.loads(path.read_text(encoding="utf-8"))

    def refresh_project(self, pid):
        """重新扫描已授权的目录，保留项目标识；已提交任务保留自己的素材快照。"""
        with self.lock:
            project = self.project(pid)
            scan = scan_directory(project["directory"], project["recursive"])
            project.update(scan, scanned_at=time.time())
            project['subtitle_vocabulary'] = self.vocabulary(scan['directory'])
            save_json(self.root / "projects" / f"{project['id']}.json", project)
            return project

    def create(self, pid, episodes=None, options=None):
        project = self.refresh_project(pid)
        opts = {"model": recommended_model(), "language": "zh", "subtitles": True, "burn_subtitles": True,
                "canvas": "source", "bgm_dir": "", "bgm_ratio": 0.4, "mood": "", "glossary": "",
                "corrections": "", "subtitle_style": normalize_style(), "output_dir": "", "title": "",
                "dialogue_book_id": "", "dialogue_correction": True}
        opts.update(project.get('subtitle_vocabulary', {}))
        supplied = options or {}
        if set(supplied) - set(opts):
            raise ValueError("未知的任务选项")
        opts.update(supplied)
        opts['subtitle_style'] = normalize_style(opts['subtitle_style'])
        parse_corrections(opts['corrections'])
        if not isinstance(opts['title'], str) or len(opts['title']) > 120:
            raise ValueError('任务名称最多120字')
        if not isinstance(opts['output_dir'], str):
            raise ValueError('输出目录必须是路径文本')
        if opts["canvas"] not in {"source", "9:16", "16:9", "1:1", "test"}:
            raise ValueError("不支持的画幅")
        ratio = float(opts["bgm_ratio"])
        if not math.isfinite(ratio) or not 0 <= ratio <= 1:
            raise ValueError("BGM 比例应在 0～100% 之间")
        opts["bgm_ratio"] = ratio
        if opts["subtitles"]:
            _resolve_model(opts["model"])
        choose_bgm(opts["bgm_dir"], opts["mood"])
        available = {e["episode"]: e for e in project["episodes"]}
        selected = sorted(set(episodes if episodes is not None else available))
        if not selected:
            raise ValueError("没有可处理的集数")
        if any(e not in available for e in selected):
            raise ValueError("请求的集数不在扫描结果中")
        if any(not available[e]["ready"] for e in selected):
            raise ValueError("所选集存在重复镜头号，请先处理冲突")
        if not isinstance(opts['dialogue_correction'], bool):
            raise ValueError('台词本校正开关须为布尔值')
        book = None
        if opts['dialogue_book_id'] and opts['dialogue_correction'] and opts['subtitles']:
            book = self.dialogue_books.get(opts['dialogue_book_id'])
            if '*' in book['episodes'] and len(selected) != 1:
                raise ValueError('未分集台词本一次只能用于一集，请选择单集或导入含集数标题的台词本')
            book['episodes'] = {number: rows for number, rows in book['episodes'].items()
                                if number == '*' or int(number) in selected}
        jid = uuid.uuid4().hex[:16]
        title = opts['title'].strip() or Path(project['directory']).name
        destination = output_folder(opts['output_dir'].strip(), title, jid) if opts['output_dir'].strip() else ''
        job = {"id": jid, "project_id": pid, "directory": project["directory"],
               "title": title, "output_dir": destination, "events": [],
               "created": time.time(), "updated": time.time(), "status": "queued", "message": "等待处理",
               "options": opts, "dialogue_book": book, "episodes": [
                   {"episode": e, "clips": copy.deepcopy(available[e]["clips"]), "status": "pending", "error": None,
                    "result": None, "needs_render": False} for e in selected]}
        with self.lock:
            self.jobs[jid] = job
            self._submit(jid)
        return self.get(jid)

    def _save(self, job):
        job["updated"] = time.time()
        save_json(self._folder(job["id"]) / "job.json", job)

    def _submit(self, jid):
        if jid in self.active:
            raise ValueError("任务正在运行")
        self.active.add(jid)
        self.cancel_flags[jid] = threading.Event()
        self.jobs[jid]["status"] = "queued"
        self.jobs[jid]["message"] = "等待处理"
        self.jobs[jid]["current_episode"] = None
        self.jobs[jid]['progress'] = {'stage': 'queued', 'message': '等待处理'}
        self._save(self.jobs[jid])
        self.executor.submit(self._run, jid)

    def get(self, jid):
        with self.lock:
            if jid not in self.jobs:
                raise KeyError("任务不存在")
            return copy.deepcopy(self.jobs[jid])

    def list(self):
        with self.lock:
            return [copy.deepcopy(j) for j in sorted(self.jobs.values(),
                    key=lambda j: j["created"], reverse=True) if not j.get('deleted_at')][:100]

    def remove(self, jid):
        with self.lock:
            if jid not in self.jobs:
                raise KeyError('任务不存在')
            if jid in self.active:
                raise ValueError('请先停止任务，等待停止完成后再删除')
            self.jobs[jid]['deleted_at'] = time.time()
            self._save(self.jobs[jid])
        return {'ok': True, 'message': '任务已从列表移除，成片和缓存保留'}

    def restore(self, jid):
        with self.lock:
            if jid not in self.jobs:
                raise KeyError('任务不存在')
            self.jobs[jid].pop('deleted_at', None)
            self._save(self.jobs[jid])
        return self.get(jid)

    def resume(self, jid, episode=None):
        with self.lock:
            job = self.jobs.get(jid)
            if not job:
                raise KeyError("任务不存在")
            if job.get('deleted_at'):
                raise ValueError('请先恢复任务再继续')
            if jid in self.active:
                raise ValueError("任务正在运行")
            if episode is not None:
                entry = next((e for e in job["episodes"] if e["episode"] == episode), None)
                if not entry:
                    raise KeyError("集数不存在")
                entry["status"] = "pending"
                entry["needs_render"] = True
            self._submit(jid)
        return self.get(jid)

    def cancel(self, jid):
        with self.lock:
            if jid not in self.jobs:
                raise KeyError("任务不存在")
            if jid in self.active:
                self.cancel_flags[jid].set()
                self.jobs[jid]["status"] = "cancelling"
                self.jobs[jid]["message"] = "正在停止；识别将在当前语音段完成后停止"
                self._save(self.jobs[jid])
        return self.get(jid)

    def episode_folder(self, jid, episode):
        job = self.get(jid)
        if not any(e["episode"] == episode for e in job["episodes"]):
            raise KeyError("集数不存在")
        return self._folder(jid) / f"episode-{episode:05d}"

    def subtitles(self, jid, episode):
        path = self.episode_folder(jid, episode) / "episode.json"
        if not path.is_file():
            raise ValueError("本集尚未完成识别")
        data = json.loads(path.read_text(encoding="utf-8"))
        data.setdefault('subtitle_style', normalize_style(self.get(jid)['options'].get('subtitle_style')))
        return data

    def edit_subtitles(self, jid, episode, rows, style=None):
        with self.lock:
            if jid in self.active:
                raise ValueError("请等待或停止任务后再校正字幕")
            folder = self.episode_folder(jid, episode)
            data = self.subtitles(jid, episode)
            cues = [Cue(**row) for row in rows]
            validate_cues(cues, data["duration_us"])
            data["cues"] = [asdict(c) for c in cues]
            data['subtitle_style'] = normalize_style(style if style is not None else data.get('subtitle_style'))
            data["manual_revision"] += 1
            save_json(folder / "episode.json", data)
            write_srt(cues, str(folder / f"第{episode:03d}集.srt"))
            entry = next(e for e in self.jobs[jid]["episodes"] if e["episode"] == episode)
            entry["needs_render"] = True
            self._save(self.jobs[jid])
            return data

    def preview_frame(self, jid, episode, values):
        folder = self.episode_folder(jid, episode)
        data = self.subtitles(jid, episode)
        return drama_preview.frame(folder / 'base.mkv', width=data['width'], height=data['height'], **values)

    def project_frame(self, pid, episode, values):
        project = self.project(pid)
        entry = next((e for e in project['episodes'] if e['episode'] == episode), None)
        if not entry or not entry['clips']:
            raise ValueError('请选择已有素材的集数')
        return drama_preview.frame(entry['clips'][0]['path'], **values)

    def preview_video(self, jid, episode):
        if jid in self.active:
            raise ValueError('请等待任务完成后再打开字幕编辑')
        return drama_preview.clean_video(self.episode_folder(jid, episode))

    def result_file(self, jid, episode, kind):
        folder = self.episode_folder(jid, episode)
        entry = next(e for e in self.get(jid)['episodes'] if e['episode'] == episode)
        suffix = {'video': '.mp4', 'srt': '.srt', 'ass': '.ass', 'timeline': '.timeline.json'}[kind]
        return Path((entry.get('result') or {}).get(kind) or folder / f'第{episode:03d}集{suffix}')

    def _run(self, jid):
        job = self.jobs[jid]

        def check():
            if self.cancel_flags[jid].is_set():
                raise Cancelled("用户已停止任务")

        def progress(event):
            with self.lock:
                prior = job.get('progress', {})
                context = {k: prior[k] for k in ('clip', 'clips', 'clip_name') if k in prior}
                job["progress"] = {**context, **event}
                job["message"] = event.get("message", "")
                log = job.setdefault('events', [])
                label = (job.get('current_episode'), event.get('stage'), event.get('message'))
                if not log or (log[-1].get('episode'), log[-1]['stage'], log[-1]['message']) != label:
                    log.append({'time': time.time(), 'episode': label[0], 'stage': label[1], 'message': label[2]})
                    del log[:-120]
                self._save(job)

        try:
            check()
            with self.lock:
                job["status"] = "running"
                self._save(job)
            for entry in job["episodes"]:
                check()
                result = entry.get("result")
                if entry["status"] == "completed" and not entry["needs_render"] and result and Path(result["video"]).is_file():
                    continue
                with self.lock:
                    entry.update(status="running", error=None)
                    job["current_episode"] = entry["episode"]
                    job['progress'] = {'stage': 'preparing'}
                    self._save(job)
                folder = self.episode_folder(jid, entry["episode"])
                try:
                    if not (entry['needs_render'] and (folder / 'episode.json').is_file() and (folder / 'base.mkv').is_file()):
                        episode_options = dict(job['options'])
                        if job.get('dialogue_book'):
                            book = job['dialogue_book']
                            episode_options['dialogue_lines'] = book['episodes'].get(str(entry['episode']), book['episodes'].get('*', []))
                            episode_options['dialogue_book_name'] = book['name']
                        prepare_episode(entry["clips"], folder, episode_options, self.root / "asr-cache", progress, check)
                    result = render_episode(folder, entry["episode"], job["options"], progress, check)
                    if job.get('output_dir'):
                        progress({'stage': 'publishing', 'message': '将成片与字幕保存到输出文件夹'})
                        result = publish(result, job['output_dir'], check)
                        save_json(folder / 'result.json', result)
                    with self.lock:
                        entry.update(status="completed", result=result, needs_render=False)
                        self._save(job)
                except Cancelled:
                    entry["status"] = "cancelled"
                    raise
                except Exception as exc:
                    with self.lock:
                        entry.update(status="failed", error=str(exc)[-4000:])
                        self._save(job)
            with self.lock:
                count = sum(e["status"] == "completed" for e in job["episodes"])
                job["status"] = "completed" if count == len(job["episodes"]) else ("partial" if count else "failed")
                job["message"] = f"已完成 {count}/{len(job['episodes'])} 集"
                self._save(job)
        except Cancelled:
            with self.lock:
                job["status"] = "cancelled"
                job["message"] = "已停止，已完成的集与识别缓存保留"
                self._save(job)
        except Exception as exc:
            with self.lock:
                job.update(status="failed", message=str(exc)[-4000:])
                self._save(job)
        finally:
            with self.lock:
                self.active.discard(jid)
                self.cancel_flags.pop(jid, None)

    def close(self):
        with self.lock:
            for flag in self.cancel_flags.values():
                flag.set()
        self.executor.shutdown(wait=False, cancel_futures=True)
