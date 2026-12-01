"""时间线数据模型。所有时间单位为微秒（与剪映一致）。"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field, asdict
from typing import Optional


def new_id() -> str:
    return str(uuid.uuid4())


def us(seconds: float) -> int:
    return int(round(seconds * 1_000_000))


@dataclass
class TimeRange:
    start: int = 0
    duration: int = 0

    @property
    def end(self) -> int:
        return self.start + self.duration

    def to_dict(self) -> dict:
        return {"start": int(self.start), "duration": int(self.duration)}


@dataclass
class Transform:
    """画面变换：缩放/平移/旋转/透明度。x/y 为相对画布中心的归一化偏移。"""
    scale: float = 1.0
    x: float = 0.0
    y: float = 0.0
    rotation: float = 0.0
    alpha: float = 1.0
    flip_h: bool = False
    flip_v: bool = False


@dataclass
class ChromaKey:
    """绿幕抠像参数。"""
    enabled: bool = False
    color: str = "0x00FF00"
    similarity: float = 0.15
    blend: float = 0.08
    despill: float = 0.5
    # 自动取景：按 alpha 边界把人物归一化到画布（占高度比例）
    autoframe: bool = True
    fill_ratio: float = 0.85   # 人物占画布高度比例
    align_bottom: bool = True  # 人物贴底对齐


@dataclass
class TextStyle:
    font_size: int = 8
    color: str = "#ffffff"
    alpha: float = 1.0
    bold: bool = False
    italic: bool = False
    stroke_width: float = 0.06
    stroke_color: str = "#000000"
    alignment: int = 1  # 0左 1中 2右
    line_spacing: float = 0.2
    has_shadow: bool = False
    pos_y: float | None = None  # 垂直位置（0~1，相对画布高度，None 用默认底部）
    box: bool = False           # 是否加不透明底框（梗图风）
    box_color: str = "#000000"
    box_alpha: float = 0.6
    subtitle_style: dict | None = None  # 工作台的规范化字幕样式，和分集预览/导出共用


@dataclass
class Segment:
    """时间线片段。target 为在时间线上的位置，source 为从素材截取的区间。"""
    material_id: str
    target: TimeRange
    source: Optional[TimeRange] = None
    speed: float = 1.0
    volume: float = 1.0
    visible: bool = True
    transform: Transform = field(default_factory=Transform)
    chroma: Optional[ChromaKey] = None
    fade_in: float = 0.0
    fade_out: float = 0.0
    id: str = field(default_factory=new_id)
    # 仅文字段使用
    text: Optional[str] = None
    text_style: Optional[TextStyle] = None

    def effective_source(self, material_duration_us: int) -> TimeRange:
        if self.source is not None:
            return self.source
        dur = int(self.target.duration * self.speed)
        dur = min(dur, material_duration_us) if material_duration_us else dur
        return TimeRange(0, dur)


@dataclass
class Track:
    type: str  # video / audio / text / sticker
    segments: list[Segment] = field(default_factory=list)
    id: str = field(default_factory=new_id)

    def add(self, seg: Segment) -> "Track":
        self.segments.append(seg)
        return self


@dataclass
class VideoMaterial:
    id: str
    path: str
    duration_us: int = 0
    width: int = 0
    height: int = 0
    has_audio: bool = False
    kind: str = "video"


@dataclass
class AudioMaterial:
    id: str
    path: str
    duration_us: int = 0
    kind: str = "audio"


@dataclass
class TextMaterial:
    id: str
    text: str
    style: TextStyle = field(default_factory=TextStyle)
    kind: str = "text"


@dataclass
class Timeline:
    width: int = 1080
    height: int = 1920
    fps: int = 30
    tracks: list[Track] = field(default_factory=list)
    materials: dict[str, object] = field(default_factory=dict)
    canvas_ratio: str = "9:16"
    # 背景：程序生成纯色/渐变，或图片
    bg_color: str | None = None          # 纯色，如 "0x2b1055"
    bg_gradient: tuple[str, str] | None = None  # 渐变（上, 下）
    bg_image: str | None = None          # 背景图片路径

    @classmethod
    def from_snapshot(cls, data: dict) -> 'Timeline':
        """从完整 dataclass 快照恢复；导出用的 to_dict 不包含所有编辑属性。"""
        timeline = cls(**{k: v for k, v in data.items() if k not in {'tracks', 'materials'}})
        if timeline.bg_gradient is not None:
            timeline.bg_gradient = tuple(timeline.bg_gradient)
        kinds = {'video': VideoMaterial, 'audio': AudioMaterial, 'text': TextMaterial}
        for material_id, item in data['materials'].items():
            props = dict(item)
            kind = props['kind']
            if kind == 'text':
                props['style'] = TextStyle(**props['style'])
            timeline.materials[material_id] = kinds[kind](**props)
        nested = {'target': TimeRange, 'source': TimeRange, 'transform': Transform,
                  'chroma': ChromaKey, 'text_style': TextStyle}
        for item in data['tracks']:
            track = Track(type=item['type'], id=item['id'])
            for segment in item['segments']:
                props = dict(segment)
                for name, factory in nested.items():
                    if props.get(name) is not None:
                        props[name] = factory(**props[name])
                track.add(Segment(**props))
            timeline.tracks.append(track)
        return timeline

    def add_track(self, ttype: str) -> Track:
        t = Track(type=ttype)
        self.tracks.append(t)
        return t

    def add_material(self, mat) -> str:
        self.materials[mat.id] = mat
        return mat.id

    def total_duration(self) -> int:
        end = 0
        for t in self.tracks:
            for s in t.segments:
                end = max(end, s.target.end)
        return end

    def to_dict(self) -> dict:
        return {
            "canvas": {"width": self.width, "height": self.height, "ratio": self.canvas_ratio},
            "fps": self.fps,
            "duration_us": self.total_duration(),
            "tracks": [
                {
                    "type": t.type,
                    "id": t.id,
                    "segments": [
                        {
                            "id": s.id,
                            "material_id": s.material_id,
                            "target": s.target.to_dict(),
                            "source": s.source.to_dict() if s.source else None,
                            "speed": s.speed,
                            "volume": s.volume,
                            "visible": s.visible,
                            "text": s.text,
                            "transform": asdict(s.transform),
                        }
                        for s in t.segments
                    ],
                }
                for t in self.tracks
            ],
            "materials": [asdict(m) if hasattr(m, "__dataclass_fields__") else m
                          for m in self.materials.values()],
        }
