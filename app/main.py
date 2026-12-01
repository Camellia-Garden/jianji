"""自动剪辑工作台 —— 桌面 GUI（对标剪映的基础操作流）。

启动:
    python -m app.main
或双击 run_app.bat

界面结构（左中右三栏）：
  左：素材库（拖入/浏览文件夹，列出视频）
  中：时间线（镜头顺序、每镜字幕、时长、速度）
  右：参数（画幅、背景、抠像、转场、BGM）+ 导出

纯 tkinter + ttkbootstrap，无重依赖。
"""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import traceback

import tkinter as tk
from tkinter import filedialog, messagebox

try:
    import ttkbootstrap as tb
    from ttkbootstrap.constants import *
    HAS_BOOTSTRAP = True
except Exception:  # noqa: BLE001
    from tkinter import ttk
    HAS_BOOTSTRAP = False

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from engine import ffmpeg_tools as ff   # noqa: E402
from engine import auto as auto_mod     # noqa: E402

VIDEO_EXT = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".flv", ".m4v")
GRADIENTS = {
    "深紫夜色": ("12082b", "2d1b4e"),
    "暗蓝科技": ("0a1628", "1b3a5c"),
    "黑金质感": ("0d0d0d", "3d2f0a"),
    "墨绿森林": ("0a1a12", "1d3b29"),
    "玫红霓虹": ("2b0a1f", "5c1b3a"),
    "纯黑": ("000000", "000000"),
}


class Clip:
    """时间线上的一个镜头。"""
    def __init__(self, path, text="", dur=None, speed=1.0):
        self.path = path
        self.text = text
        self.dur = dur      # None = 整段
        self.speed = speed
        try:
            self.info = ff.probe(path)
        except Exception:
            self.info = {"duration_us": 0, "width": 0, "height": 0, "has_audio": False}

    @property
    def name(self):
        return os.path.basename(self.path)

    @property
    def full_sec(self):
        return self.info["duration_us"] / 1e6

    @property
    def use_sec(self):
        d = self.full_sec if self.dur is None else min(self.dur, self.full_sec)
        return d

    @property
    def out_sec(self):
        return self.use_sec / (self.speed or 1.0)


class App:
    def __init__(self):
        if HAS_BOOTSTRAP:
            self.root = tb.Window(themename="darkly")
        else:
            self.root = tk.Tk()
        self.root.title("自动剪辑工作台  ·  Agent-MV")
        self.root.geometry("1280x800")
        self.root.minsize(1100, 700)

        self.clips: list[Clip] = []
        self.sel_index = -1
        self.render_queue: queue.Queue = queue.Queue()
        self.rendering = False

        self._build_ui()
        self._poll_queue()

    # ---------------- UI ----------------
    def _build_ui(self):
        root = self.root

        # 顶部工具条
        top = tk.Frame(root)
        top.pack(side="top", fill="x", padx=8, pady=6)
        tk.Label(top, text="自动剪辑工作台", font=("Microsoft YaHei", 14, "bold")).pack(side="left")
        tk.Button(top, text="添加素材", command=self.add_files).pack(side="left", padx=6)
        tk.Button(top, text="添加文件夹", command=self.add_folder).pack(side="left")
        tk.Button(top, text="清空", command=self.clear_clips).pack(side="left", padx=6)

        body = tk.Frame(root)
        body.pack(fill="both", expand=True, padx=8, pady=4)

        # 左：素材库
        left = tk.LabelFrame(body, text=" 素材库 ", padx=4, pady=4)
        left.pack(side="left", fill="both", expand=False)
        self.media_list = tk.Listbox(left, width=28, height=30, exportselection=False)
        self.media_list.pack(side="left", fill="both", expand=True)
        sb = tk.Scrollbar(left, command=self.media_list.yview)
        sb.pack(side="right", fill="y")
        self.media_list.config(yscrollcommand=sb.set)
        self.media_list.bind("<Double-Button-1>", lambda e: self.add_selected_media())

        # 中：时间线
        mid = tk.LabelFrame(body, text=" 时间线（双击条目编辑字幕/时长） ", padx=4, pady=4)
        mid.pack(side="left", fill="both", expand=True, padx=8)
        self.timeline = tk.Listbox(mid, height=28, exportselection=False,
                                   font=("Consolas", 10))
        self.timeline.pack(fill="both", expand=True)
        self.timeline.bind("<<ListboxSelect>>", self.on_timeline_select)
        self.timeline.bind("<Double-Button-1>", self.edit_clip)
        btns = tk.Frame(mid)
        btns.pack(fill="x", pady=4)
        tk.Button(btns, text="↑ 上移", command=lambda: self.move_clip(-1)).pack(side="left")
        tk.Button(btns, text="↓ 下移", command=lambda: self.move_clip(1)).pack(side="left", padx=4)
        tk.Button(btns, text="编辑", command=self.edit_clip).pack(side="left")
        tk.Button(btns, text="删除", command=self.del_clip).pack(side="left", padx=4)

        # 右：参数
        right = tk.LabelFrame(body, text=" 输出设置 ", padx=6, pady=6)
        right.pack(side="right", fill="y")

        tk.Label(right, text="画幅").pack(anchor="w")
        self.ratio_var = tk.StringVar(value="9:16 竖屏 1080x1920")
        for r in ("9:16 竖屏 1080x1920", "16:9 横屏 1920x1080",
                  "1:1 方形 1080x1080", "3:4 竖版 1080x1440"):
            tk.Radiobutton(right, text=r, variable=self.ratio_var, value=r).pack(anchor="w")

        tk.Label(right, text="背景").pack(anchor="w", pady=(10, 0))
        self.bg_var = tk.StringVar(value="深紫夜色")
        om = tk.OptionMenu(right, self.bg_var, *GRADIENTS.keys())
        om.pack(anchor="w", fill="x")

        tk.Label(right, text="转场").pack(anchor="w", pady=(10, 0))
        self.trans_var = tk.StringVar(value="fade")
        tk.OptionMenu(right, self.trans_var, "fade", "fade_slow", "none").pack(anchor="w", fill="x")

        self.chroma_var = tk.BooleanVar(value=True)
        tk.Checkbutton(right, text="绿幕抠像（自动检测绿幕色）",
                       variable=self.chroma_var).pack(anchor="w", pady=(10, 0))

        tk.Label(right, text="人物大小").pack(anchor="w", pady=(8, 0))
        self.fill_var = tk.DoubleVar(value=0.78)
        tk.Scale(right, from_=0.4, to=1.0, resolution=0.02, orient="horizontal",
                 variable=self.fill_var, length=170).pack(anchor="w")

        tk.Label(right, text="BGM").pack(anchor="w", pady=(10, 0))
        self.bgm_var = tk.StringVar(value="")
        bgm_row = tk.Frame(right)
        bgm_row.pack(fill="x")
        tk.Entry(bgm_row, textvariable=self.bgm_var, width=16).pack(side="left")
        tk.Button(bgm_row, text="...", command=self.pick_bgm, width=3).pack(side="left")
        tk.Label(right, text="BGM 音量").pack(anchor="w")
        self.bgmvol_var = tk.DoubleVar(value=0.18)
        tk.Scale(right, from_=0, to=1, resolution=0.02, orient="horizontal",
                 variable=self.bgmvol_var, length=170).pack(anchor="w")

        tk.Button(right, text="▶  生成视频", bg="#2e7d32", fg="white",
                  font=("Microsoft YaHei", 12, "bold"),
                  command=self.render).pack(fill="x", pady=(16, 4))
        self.open_out_btn = tk.Button(right, text="打开输出目录", command=self.open_out)
        self.open_out_btn.pack(fill="x")

        # 底部状态
        self.status = tk.Label(root, text="就绪", anchor="w", relief="sunken")
        self.status.pack(side="bottom", fill="x")

        self.progress = tk.DoubleVar(value=0)
        self.pbar = tk.Scale(root, from_=0, to=100, orient="horizontal", showvalue=False,
                             variable=self.progress, state="disabled")
        self.pbar.pack(side="bottom", fill="x", padx=8)

    # ---------------- 素材 ----------------
    def add_files(self):
        files = filedialog.askopenfilenames(
            title="选择视频素材",
            filetypes=[("视频", " ".join("*" + e for e in VIDEO_EXT)), ("全部", "*.*")])
        for f in files:
            self.media_list.insert("end", os.path.basename(f))
            self._media_paths = getattr(self, "_media_paths", [])
            self._media_paths.append(f)

    def add_folder(self):
        d = filedialog.askdirectory(title="选择素材文件夹")
        if not d:
            return
        self._media_paths = getattr(self, "_media_paths", [])
        n = 0
        for f in sorted(os.listdir(d)):
            if f.lower().endswith(VIDEO_EXT):
                self.media_list.insert("end", f)
                self._media_paths.append(os.path.join(d, f))
                n += 1
        self.set_status(f"已载入 {n} 个素材")

    def add_selected_media(self):
        sel = self.media_list.curselection()
        if not sel:
            return
        paths = getattr(self, "_media_paths", [])
        idx = sel[0]
        if idx >= len(paths):
            return
        self.clips.append(Clip(paths[idx]))
        self.refresh_timeline()

    def clear_clips(self):
        self.clips.clear()
        self.sel_index = -1
        self.refresh_timeline()

    # ---------------- 时间线 ----------------
    def refresh_timeline(self):
        self.timeline.delete(0, "end")
        total = 0.0
        for i, c in enumerate(self.clips):
            total += c.out_sec
            sp = f" {c.speed:g}x" if c.speed != 1.0 else ""
            txt = f"{i+1:02d} | {c.out_sec:5.1f}s | {c.name[:22]:<22}{sp} | {c.text}"
            self.timeline.insert("end", txt)
        self.set_status(f"{len(self.clips)} 个镜头，总时长 {total:.1f}s")

    def on_timeline_select(self, _e=None):
        sel = self.timeline.curselection()
        self.sel_index = sel[0] if sel else -1

    def move_clip(self, d):
        if self.sel_index < 0:
            return
        i = self.sel_index
        j = i + d
        if 0 <= j < len(self.clips):
            self.clips[i], self.clips[j] = self.clips[j], self.clips[i]
            self.refresh_timeline()
            self.timeline.selection_set(j)
            self.sel_index = j

    def del_clip(self):
        if self.sel_index < 0:
            return
        self.clips.pop(self.sel_index)
        self.sel_index = -1
        self.refresh_timeline()

    def edit_clip(self, _e=None):
        if self.sel_index < 0:
            return
        c = self.clips[self.sel_index]
        win = tk.Toplevel(self.root)
        win.title(f"编辑镜头 - {c.name}")
        win.geometry("420x260")
        win.transient(self.root)

        tk.Label(win, text="字幕文本").pack(anchor="w", padx=10, pady=(10, 0))
        txt = tk.Text(win, height=3, width=40)
        txt.insert("1.0", c.text)
        txt.pack(padx=10)

        row = tk.Frame(win)
        row.pack(fill="x", padx=10, pady=8)
        tk.Label(row, text="时长(秒，空=整段)").pack(side="left")
        dur_var = tk.StringVar(value="" if c.dur is None else f"{c.dur:g}")
        tk.Entry(row, textvariable=dur_var, width=8).pack(side="left", padx=4)
        tk.Label(row, text="倍速").pack(side="left", padx=(10, 0))
        sp_var = tk.StringVar(value=f"{c.speed:g}")
        tk.Entry(row, textvariable=sp_var, width=6).pack(side="left", padx=4)

        info = (f"原素材：{c.name}   {c.full_sec:.1f}s   "
                f"{c.info['width']}x{c.info['height']}")
        tk.Label(win, text=info, fg="gray").pack(anchor="w", padx=10)

        def ok():
            c.text = txt.get("1.0", "end").strip()
            d = dur_var.get().strip()
            try:
                c.dur = float(d) if d else None
            except ValueError:
                c.dur = None
            try:
                c.speed = max(0.25, min(4.0, float(sp_var.get().strip() or 1)))
            except ValueError:
                c.speed = 1.0
            self.refresh_timeline()
            win.destroy()

        tk.Button(win, text="确定", command=ok).pack(pady=8)

    def pick_bgm(self):
        f = filedialog.askopenfilename(
            title="选择背景音乐",
            filetypes=[("音频", "*.mp3 *.wav *.m4a *.aac *.flac"), ("全部", "*.*")])
        if f:
            self.bgm_var.set(f)

    # ---------------- 渲染 ----------------
    def render(self):
        if self.rendering:
            messagebox.showinfo("提示", "正在渲染中…")
            return
        if not self.clips:
            messagebox.showwarning("提示", "时间线是空的，先添加素材")
            return

        out = filedialog.asksaveasfilename(
            title="保存视频", defaultextension=".mp4",
            filetypes=[("MP4", "*.mp4")], initialfile="output.mp4")
        if not out:
            return

        ratio = self.ratio_var.get()
        W, H = {
            "9:16 竖屏 1080x1920": (1080, 1920),
            "16:9 横屏 1920x1080": (1920, 1080),
            "1:1 方形 1080x1080": (1080, 1080),
            "3:4 竖版 1080x1440": (1080, 1440),
        }[ratio]

        script = []
        for c in self.clips:
            script.append((c.path, c.text, c.dur, c.speed))

        bg = GRADIENTS[self.bg_var.get()]
        bgm = self.bgm_var.get().strip() or None
        chroma = bool(self.chroma_var.get())
        fill = float(self.fill_var.get())
        trans = self.trans_var.get()
        bgmv = float(self.bgmvol_var.get())

        self.rendering = True
        self.progress.set(0)
        self.set_status("正在渲染…")

        def work():
            try:
                total = len(script)

                def prog(i, n):
                    self.render_queue.put(("progress", i / n * 100))

                auto_mod.make_video(
                    script, out, width=W, height=H,
                    bg_gradient=bg, fill_ratio=fill,
                    do_chroma=chroma, transition=trans,
                    bgm=bgm, bgm_volume=bgmv,
                    progress=prog,
                )
                self.render_queue.put(("done", out))
            except Exception:  # noqa: BLE001
                self.render_queue.put(("error", traceback.format_exc()))

        threading.Thread(target=work, daemon=True).start()

    def _poll_queue(self):
        try:
            while True:
                kind, payload = self.render_queue.get_nowait()
                if kind == "progress":
                    self.progress.set(payload)
                elif kind == "done":
                    self.rendering = False
                    self.progress.set(100)
                    self._last_out = payload
                    self.set_status(f"完成：{payload}")
                    if messagebox.askyesno("完成", f"视频已生成：\n{payload}\n\n是否打开所在文件夹？"):
                        self.open_out()
                elif kind == "error":
                    self.rendering = False
                    self.progress.set(0)
                    self.set_status("渲染失败")
                    messagebox.showerror("渲染失败", payload[-1500:])
        except queue.Empty:
            pass
        self.root.after(120, self._poll_queue)

    def open_out(self):
        p = getattr(self, "_last_out", "")
        d = os.path.dirname(p) if p else os.getcwd()
        if os.path.isdir(d):
            try:
                os.startfile(d)  # noqa: S606
            except Exception:
                pass

    def set_status(self, s):
        self.status.config(text=s)

    def run(self):
        self.root.mainloop()


def main():
    App().run()


if __name__ == "__main__":
    main()
