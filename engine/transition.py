"""转场效果。

ffmpeg 4.2 无 xfade 滤镜，顺序拼接模型下真正的交叉淡化需要重构时间线。
本模块提供两类可靠实现：

1. 段内淡入淡出（dithered fade）——在每段视频首尾加 fade，视觉上形成
   "黑场过渡"，是剪映里最常用也最稳的转场。
2. 画面效果——闪白、抖动等。

用法：把返回的滤镜片段追加到该段的视频链末尾（在 format/scale 之后）。
"""


def seg_fade_filter(fade_in: float, fade_out: float, duration: float) -> str:
    """返回追加到单段视频链的 fade 滤镜串（参数：秒）。"""
    parts = []
    if fade_in > 0:
        parts.append(f"fade=t=in:st=0:d={fade_in:.3f}")
    if fade_out > 0 and duration > fade_out:
        st = max(0.0, duration - fade_out)
        parts.append(f"fade=t=out:st={st:.3f}:d={fade_out:.3f}")
    return (",".join(parts)) if parts else ""


def seg_audio_fade_filter(fade_in: float, fade_out: float, duration: float) -> str:
    """音频淡入淡出。"""
    parts = []
    if fade_in > 0:
        parts.append(f"afade=t=in:st=0:d={fade_in:.3f}")
    if fade_out > 0 and duration > fade_out:
        st = max(0.0, duration - fade_out)
        parts.append(f"afade=t=out:st={st:.3f}:d={fade_out:.3f}")
    return (",".join(parts)) if parts else ""


def flash_filter(at: float) -> str:
    """闪白（在 at 秒处短暂提亮）。"""
    return f"eq=brightness='if(between(t,{at:.3f},{at + 0.08:.3f}),0.35,0)'"


TRANSITION_PRESETS = {
    "none":      {"fade_in": 0.0, "fade_out": 0.0, "label": "硬切"},
    "fade":      {"fade_in": 0.25, "fade_out": 0.25, "label": "淡入淡出"},
    "fade_slow": {"fade_in": 0.5, "fade_out": 0.5, "label": "慢淡"},
    "cut":       {"fade_in": 0.0, "fade_out": 0.0, "label": "直切"},
}
