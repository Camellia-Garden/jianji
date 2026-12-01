"""剪映式自动剪辑引擎 —— 核心包。

模块划分：
  ffmpeg_tools : 定位并调用 ffmpeg/ffprobe、探测媒体
  model        : 低频时间线数据模型（Timeline/Track/Segment/Project），微秒计时
  script       : 面向 agent 的高层剪辑脚本（EditScript）解析
  subtitle     : SRT/ASS 字幕生成
  render       : 用 ffmpeg 把时间线渲染成 mp4
  jianying     : 导出剪映草稿工程
  cli          : 命令行接口（agent 入口）
"""
__version__ = "0.1.0"
