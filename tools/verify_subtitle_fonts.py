"""验证实际字体选择，以及暂停预览和视频导出同帧像素一致性。"""
from pathlib import Path
from io import BytesIO
import hashlib
import json
import subprocess
import sys
import tempfile
import numpy as np
from PIL import Image, ImageDraw, ImageFont

BASE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BASE))
from engine import subtitle as sub, ffmpeg_tools as ff
from engine.fonts import list_fonts
from engine.drama_preview import frame
from make_demo import make_clip


def main():
    out=BASE/'probe_frames/theme-fonts';out.mkdir(parents=True,exist_ok=True)
    fonts=list_fonts();rows=[]
    with tempfile.TemporaryDirectory(prefix='fenjing-font-check-') as tmp:
        source=make_clip(Path(tmp)/'sample.mp4', duration=4)
        for font in fonts:
            style=sub.normalize_style({'font_name':font['font_name'],'font_size_ratio':.08,'bold':False})
            ass=Path(tmp)/'font.ass'
            sub.write_ass([sub.Cue(0,1000000,'土路、堰塘、陈简，我去！')],str(ass),width=854,height=480,**style)
            result=subprocess.run([ff.ffmpeg_bin(),'-hide_banner','-loglevel','verbose','-f','lavfi',
                '-i','color=s=854x480:d=1','-vf',sub.burn_filter(str(ass)),'-frames:v','1','-f','null','-'],capture_output=True)
            log=result.stderr.decode('utf-8',errors='replace')
            selection=[line for line in log.splitlines() if 'fontselect:' in line]
            assert result.returncode==0 and selection,log
            if font.get('filename'):
                assert Path(font['filename']).stem in '\n'.join(selection),selection
            data=frame(source,time_us=3000000,text='土路、堰塘、陈简，我去！',style=style)
            (out/(font['id']+'.jpg')).write_bytes(data)
            rows.append({'id':font['id'],'label':font['label'],'hash':hashlib.sha256(data).hexdigest(),'fontselect':selection})
        assert len({r['hash'] for r in rows})==len(fonts)
        # 独立合成底色排除源视频时间抖动，只比较字体/描边/阴影/位置。
        base=Path(tmp)/'base.mp4';rendered=out/'large-font-export.mp4';ass=Path(tmp)/'large.ass'
        ff.run([ff.ffmpeg_bin(),'-y','-f','lavfi','-i','color=c=0x192b41:s=640x480:r=30:d=1',
                '-c:v','libx264','-pix_fmt','yuv420p',str(base)])
        style=sub.normalize_style({'font_name':'ZCOOL KuaiLe','font_size_ratio':.18,'position_y_ratio':.68,
            'position_x_ratio':.55,'color':'#ffe36b','outline_color':'#302840','outline':3,'shadow':2,'bold':False})
        sub.write_ass([sub.Cue(0,1000000,'陈简，我去！')],str(ass),width=640,height=480,**style)
        ff.run([ff.ffmpeg_bin(),'-y','-i',str(base),'-vf',sub.burn_filter(str(ass)),
                '-c:v','libx264','-crf','18','-pix_fmt','yuv420p',str(rendered)])
        preview=frame(base,time_us=400000,text='陈简，我去！',style=style)
        (out/'large-font-preview.jpg').write_bytes(preview)
        target=out/'large-font-export.png'
        ff.run([ff.ffmpeg_bin(),'-y','-ss','0.4','-i',str(rendered),'-frames:v','1',str(target)])
        a=np.asarray(Image.open(BytesIO(preview)).convert('RGB'),dtype=float)
        b=np.asarray(Image.open(target).convert('RGB'),dtype=float)
        delta=float(np.abs(a-b).mean());assert delta<3,delta
    sheet=Image.new('RGB',(960,len(fonts)*174),'#ecf0f6');draw=ImageDraw.Draw(sheet)
    label=ImageFont.truetype(str(BASE/'app/data/fonts/SourceHanSansSC-Regular.otf'),20)
    for index,font in enumerate(fonts):
        im=Image.open(out/(font['id']+'.jpg')).crop((40,355,814,480));sheet.paste(im,(170,index*174+20))
        draw.text((16,index*174+65),font['label'],font=label,fill='#263b52')
    sheet.save(out/'fonts-contact-sheet.jpg')
    (out/'verification.json').write_text(json.dumps({'ok':True,'fonts':rows,'preview_export_mean_error':delta,
        'subtitle_style':style},ensure_ascii=False,indent=2),encoding='utf-8')
    print('FONT_RENDER_AND_EXPORT_OK',len(fonts),'fonts, pixel error',round(delta,4))


if __name__=='__main__':main()
