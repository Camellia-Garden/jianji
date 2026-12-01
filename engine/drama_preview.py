"""字幕预览使用与导出相同的ASS渲染；无字幕视频用于播放时编辑。"""
from pathlib import Path
import subprocess
import tempfile
import uuid

from . import ffmpeg_tools as ff, subtitle as sub
from .drama_render import run_ffmpeg


def frame(path, *, time_us=0, text='', style=None, canvas='source', width=None, height=None):
    style = sub.normalize_style(style)
    info = ff.probe(str(path))
    if not info['has_video']:
        raise ValueError('没有可预览的视频画面')
    if not 0 <= time_us < info['duration_us']:
        raise ValueError('预览时间超出视频范围')
    if width is None or height is None:
        width, height = {'9:16': (1080,1920), '16:9': (1920,1080), '1:1': (1080,1080),
                         'test': (320,240)}.get(canvas, (info['width'],info['height']))
    width, height = max(2, width // 2 * 2), max(2, height // 2 * 2)
    with tempfile.TemporaryDirectory(prefix='fenjing-preview-') as tmp:
        ass = Path(tmp) / 'preview.ass'
        sub.write_ass([sub.Cue(0, 86400000000, text)] if text else [], str(ass),
                      width=width, height=height, **style)
        vf = (f'scale={width}:{height}:force_original_aspect_ratio=decrease,'
              f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,' + sub.burn_filter(str(ass)) +
              ',scale=w=min(960\\,iw):h=min(720\\,ih):force_original_aspect_ratio=decrease')
        result = subprocess.run([ff.ffmpeg_bin(), '-v','error','-ss',str(time_us/1e6),'-i',str(path),
                                 '-vf',vf,'-frames:v','1','-threads','2','-f','image2pipe','-vcodec','mjpeg','-'],
                                capture_output=True, timeout=40,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if result.returncode or not result.stdout:
            raise RuntimeError('预览生成失败：' + result.stderr.decode('utf-8',errors='replace')[-1000:])
        return result.stdout


def clean_video(folder):
    folder = Path(folder)
    output = folder / 'preview.mp4'
    base = folder / 'base.mkv'
    if not base.is_file():
        raise ValueError('本集尚未准备好预览视频')
    if output.is_file() and output.stat().st_mtime_ns >= base.stat().st_mtime_ns:
        return output
    temp = folder / f'preview-{uuid.uuid4().hex}.partial.mp4'
    try:
        run_ffmpeg([ff.ffmpeg_bin(),'-y','-i',base,'-map','0:v:0','-map','0:a:0?',
                    '-c:v','copy','-c:a','aac','-b:a','160k','-movflags','+faststart',temp])
        temp.replace(output)
    finally:
        temp.unlink(missing_ok=True)
    return output
