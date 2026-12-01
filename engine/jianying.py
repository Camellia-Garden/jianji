"""把 Timeline 导出为剪映（JianyingPro 9.9）可加载的草稿工程。

依据 analysis/draft_format.md 逆向得到的明文 schema 生成。目标：
  - 生成的工程能被剪映 9.9 打开、预览、继续精修；
  - 素材拷贝进草稿目录，用 ##_draftpath_placeholder_<UID>_## 相对路径引用。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid

from .model import Timeline, Segment, VideoMaterial, AudioMaterial, TextMaterial
from . import ffmpeg_tools as ff


def _uid() -> str:
    return str(uuid.uuid4()).upper()


def _now_us() -> int:
    import time
    return int(time.time() * 1_000_000)


def _copy_into(draft_dir: str, sub: str, src: str) -> str:
    """把素材拷入草稿子目录，返回相对文件名。"""
    os.makedirs(os.path.join(draft_dir, sub), exist_ok=True)
    h = hashlib.md5(os.path.abspath(src).encode("utf-8")).hexdigest()
    ext = os.path.splitext(src)[1] or ".bin"
    name = f"{h}{ext}"
    dst = os.path.join(draft_dir, sub, name)
    if not os.path.exists(dst):
        shutil.copy2(src, dst)
    return name


def _style_to_content(text: str, style) -> str:
    content = {
        "text": text,
        "styles": [
            {
                "size": style.font_size,
                "fill": {
                    "alpha": style.alpha,
                    "content": {
                        "render_type": "solid",
                        "solid": {"alpha": 1, "color": _hex_to_rgb(style.color)},
                    },
                },
                "font": {"id": "", "path": ""},
                "strokes": [
                    {
                        "width": style.stroke_width,
                        "alpha": 1,
                        "content": {
                            "render_type": "solid",
                            "solid": {"alpha": 1, "color": _hex_to_rgb(style.stroke_color)},
                        },
                    }
                ],
                "range": [0, len(text)],
            }
        ],
    }
    return json.dumps(content, ensure_ascii=False)


def _hex_to_rgb(h: str) -> list[float]:
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return [int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0]


def export(tl: Timeline, draft_root: str, draft_name: str) -> str:
    """导出草稿到 draft_root/draft_name，返回草稿目录路径。"""
    draft_dir = os.path.join(draft_root, draft_name)
    os.makedirs(draft_dir, exist_ok=True)
    ph = f"##_draftpath_placeholder_{_uid()}_##"

    # ---- 分类收集 ----
    videos, audios, texts = [], [], []
    speeds, scms, canvases, beats, anims = [], [], [], [], []
    tracks_out = []

    for track in tl.tracks:
        segs_out = []
        for seg in track.segments:
            mat = tl.materials.get(seg.material_id)
            if mat is None:
                continue
            if isinstance(mat, VideoMaterial):
                fname = _copy_into(draft_dir, "video", mat.path)
                vid = _uid()
                videos.append(_video_mat(vid, mat, fname, ph))
                # extra refs
                sp = _uid(); speeds.append(_speed(sp, seg.speed))
                sc = _uid(); scms.append(_scm(sc))
                cv = _uid(); canvases.append(_canvas(cv))
                extra = [sp, sc, cv]
                segs_out.append(_seg(seg, vid, extra, kind="video"))
            elif isinstance(mat, AudioMaterial):
                fname = _copy_into(draft_dir, "audio", mat.path)
                aid = _uid()
                audios.append(_audio_mat(aid, mat, fname, ph))
                sp = _uid(); speeds.append(_speed(sp, seg.speed))
                sc = _uid(); scms.append(_scm(sc))
                segs_out.append(_seg(seg, aid, [sp, sc], kind="audio"))
            elif isinstance(mat, TextMaterial):
                tid = _uid()
                texts.append(_text_mat(tid, mat))
                segs_out.append(_seg(seg, tid, [], kind="text"))
        if segs_out:
            tracks_out.append({"id": _uid(), "type": track.type, "segments": segs_out,
                               "flag": 0, "attribute": 0, "is_default_name": True,
                               "name": ""})

    duration = tl.total_duration()

    content = {
        "id": _uid(),
        "version": 400000,
        "new_version": "127.0.0",
        "name": draft_name,
        "fps": tl.fps,
        "duration": duration,
        "color_space": -1,
        "source": "default",
        "create_time": _now_us(),
        "update_time": _now_us(),
        "canvas_config": {
            "dom_width": 0, "dom_height": 0, "ratio": tl.canvas_ratio,
            "width": tl.width, "height": tl.height, "background": None,
        },
        "config": _default_config(),
        "materials": {
            "videos": videos, "audios": audios, "texts": texts,
            "speeds": speeds, "sound_channel_mappings": scms,
            "canvases": canvases, "beats": beats, "material_animations": anims,
            "images": [], "stickers": [], "effects": [], "video_effects": [],
            "transitions": [], "audio_fades": [], "audio_effects": [],
            "placeholders": [], "placeholder_infos": [], "chromas": [],
            "text_templates": [], "common_mask": [], "masks": [],
            "vocal_separations": [], "vocal_beautifys": [], "hsl": [],
            "color_curves": [], "primary_color_wheels": [], "log_color_wheels": [],
            "smart_crops": [], "smart_relights": [], "realtime_denoises": [],
            "manual_deformations": [], "shop_effects": [], "shapes": [],
            "digital_humans": [], "green_screens": [], "drafts": [],
            "material_colors": [], "multi_language_refs": [],
            "plugin_effects": [], "time_marks": [], "flowers": [],
            "tail_leaders": [], "loudnesses": [], "audio_balances": [],
            "audio_track_indexes": [], "ai_translates": [], "handwrites": [],
            "audio_tones": [], "video_trackings": [], "cartoon_likes": [],
        },
        "tracks": tracks_out,
        "keyframes": {"videos": [], "audios": [], "texts": [], "stickers": [],
                      "filters": [], "adjusts": [], "handwrites": [], "effects": []},
        "keyframe_graph_list": [],
        "relationships": [],
        "extra_info": None,
        "platform": _platform(),
        "last_modified_platform": _platform(),
        "lyrics_effects": [],
        "mutable_config": None,
        "free_render_index_mode_on": False,
        "render_index_track_mode_on": True,
        "is_drop_frame_timecode": False,
        "static_cover_image_path": "",
        "retouch_cover": None,
        "cover": None,
        "time_marks": None,
        "group_container": None,
        "path": "",
    }

    with open(os.path.join(draft_dir, "draft_content.json"), "w", encoding="utf-8") as f:
        json.dump(content, f, ensure_ascii=False)

    _write_meta(draft_dir, draft_name, duration)
    _write_settings(draft_dir)
    return draft_dir


# ---------- 子结构 ----------

def _video_mat(vid: str, mat: VideoMaterial, fname: str, ph: str) -> dict:
    return {
        "id": vid, "type": "video",
        "path": f"{ph}/video/{fname}", "media_path": "", "local_id": "",
        "has_audio": mat.has_audio, "reverse_path": "", "intensifies_path": "",
        "reverse_intensifies_path": "", "intensifies_audio_path": "", "cartoon_path": "",
        "width": mat.width, "height": mat.height,
        "category_id": "", "category_name": "",
        "material_id": _uid(), "material_name": fname, "material_url": "",
        "crop_ratio": "free", "crop_scale": 1, "extra_type_option": 0,
        "source": 7, "source_platform": 19, "formula_id": "", "check_flag": 65535,
        "is_unified_beauty_mode": False, "picture_from": "none",
        "duration": mat.duration_us, "live_photo_timestamp": -1,
        "crop": {"upper_left_x": 0, "upper_left_y": 0, "upper_right_x": 1,
                 "upper_right_y": 0, "lower_left_x": 0, "lower_left_y": 1,
                 "lower_right_x": 1, "lower_right_y": 1},
        "audio_fade": None,
        "matting": {"path": "", "has_use_quick_brush": False,
                    "has_use_quick_eraser": False, "reverse": False,
                    "custom_matting_id": "", "blendMode": 0, "blendColor": "",
                    "flag": 0, "expansion": 0, "feather": 0,
                    "interactiveTime": [], "strokes": []},
        "stable": {"stable_level": 0, "matrix_path": "",
                   "time_range": {"start": 0, "duration": 0}},
        "video_algorithm": {"path": "", "time_range": None,
                            "complement_frame_config": None,
                            "motion_blur_config": None, "deflicker": None,
                            "noise_reduction": None, "quality_enhance": None,
                            "super_resolution": None, "video_stable": None},
        # —— 兼容性可选字段（缺省安全值）——
        "aigc_history_id": "", "aigc_item_id": "", "aigc_type": "none",
        "beauty_body_preset_id": "", "beauty_face_preset_infos": [],
        "freeze": None, "has_sound_separated": False,
        "is_ai_generate_content": False, "is_copyright": False,
        "is_text_edit_overdub": False, "live_photo_cover_path": "",
        "local_material_from": "", "local_material_id": "",
        "multi_camera_info": None, "object_locked": False,
        "origin_material_id": "", "picture_set_category_id": "",
        "picture_set_category_name": "", "request_id": "",
        "smart_match_info": None, "smart_motion": None, "team_id": "",
    }


def _audio_mat(aid: str, mat: AudioMaterial, fname: str, ph: str) -> dict:
    return {
        "id": aid, "type": "extract", "name": fname,
        "path": f"{ph}/audio/{fname}", "category_name": "", "music_id": "",
        "text_id": "", "tone_type": "", "source_platform": 1, "video_id": "",
        "effect_id": "", "resource_id": "", "third_resource_id": "",
        "category_id": "", "intensifies_path": "", "formula_id": "",
        "check_flag": 1, "team_id": "", "local_material_id": "",
        "source_from": "", "copyright_limit_type": "none",
        "aigc_history_id": "", "aigc_item_id": "", "music_source": "",
        "pgc_id": "", "pgc_name": "", "ai_music_type": 0, "lyric_type": 0,
        "tts_task_id": "", "tts_generate_scene": "", "ai_music_generate_scene": 0,
        "duration": mat.duration_us, "app_id": 0,
        "similiar_music_info": {"original_song_id": "", "original_song_name": ""},
        "wave_points": [],
    }


def _text_mat(tid: str, mat: TextMaterial) -> dict:
    st = mat.style
    return {
        "id": tid, "name": "", "type": "text",
        "content": _style_to_content(mat.text, st),
        "base_content": "", "text": mat.text,
        "global_alpha": st.alpha,
        "background_color": "", "background_alpha": 1, "background_style": 0,
        "background_fill": "", "background_width": 0.1, "background_height": 0.1,
        "background_round_radius": 0.4, "background_vertical_offset": 0,
        "background_horizontal_offset": 0,
        "layer_weight": 0, "letter_spacing": 0, "line_spacing": st.line_spacing,
        "line_max_width": 0.82, "force_apply_line_max_width": False,
        "has_shadow": st.has_shadow, "shadow_color": "", "shadow_alpha": 0.8,
        "shadow_smoothing": 1, "shadow_distance": 8, "shadow_angle": -45,
        "shadow_point": {"x": 1.0182337649086284, "y": -1.0182337649086284},
        "border_alpha": 1, "border_color": st.stroke_color,
        "border_width": st.stroke_width, "style_name": "",
        "text_color": st.color, "text_alpha": st.alpha,
        "font_name": "", "font_title": "none", "font_size": st.font_size,
        "font_path": "", "font_id": "", "font_resource_id": "",
        "font_category_id": "", "font_category_name": "",
        "font_source_platform": 0, "font_team_id": "",
        "font_third_resource_id": "", "font_url": "",
        "fonts": [], "initial_scale": 1, "typesetting": 0,
        "alignment": st.alignment, "line_feed": 1,
        "use_effect_default_color": True, "is_rich_text": False,
        "bold_width": 0.0, "italic_degree": 0, "underline": False,
        "underline_offset": 0.22, "underline_width": 0.05,
        "sub_type": 3, "check_flag": 63, "text_size": st.font_size,
        "add_type": 0, "recognize_type": 0, "language": "",
        "recognize_task_id": "", "group_id": "", "lyric_group_id": "",
        "multi_language_current": "none", "text_to_audio_ids": [],
        "tts_auto_update": False, "text_preset_resource_id": "",
        "preset_id": "", "preset_name": "", "preset_category": "",
        "preset_category_id": "", "preset_index": 0,
        "preset_has_set_alignment": False,
        "shape_clip_x": False, "shape_clip_y": False,
        "ktv_color": "", "source_from": "", "ssml_content": "",
        "fixed_width": -1, "fixed_height": -1, "inner_padding": -1,
        "is_blank_text": False, "is_lyric_effect": False,
        "is_words_linear": False, "oneline_cutoff": False,
        "cutoff_postfix": "", "subtitle_keywords": None,
        "subtitle_template_original_fontsize": 0,
        "text_curve": None, "words": {"start_time": [], "end_time": [], "text": []},
        "fonts_extra": None, "original_size": [], "relevance_segment": [],
        "caption_template_info": {"resource_id": "", "third_resource_id": "",
                                    "resource_name": "", "effect_id": ""},
        "combo_info": {"text_templates": []},
        "lyrics_template": {"resource_id": "", "resource_name": "",
                            "panel": "", "effect_id": ""},
        "rich_text_command": {"isDirty": False, "exeState": 0, "iOpCode": -1,
                              "iParam1": 0, "iParam2": 0, "strParam": ""},
    }


def _seg(seg: Segment, material_id: str, extra: list, kind: str) -> dict:
    src = None
    if seg.source is not None and kind != "text":
        src = {"start": seg.source.start, "duration": seg.source.duration}
    return {
        "id": seg.id,
        "material_id": material_id,
        "target_timerange": {"start": seg.target.start, "duration": seg.target.duration},
        "source_timerange": src,
        "speed": seg.speed,
        "volume": seg.volume,
        "visible": seg.visible,
        "clip": {
            "rotation": seg.transform.rotation, "alpha": seg.transform.alpha,
            "scale": {"x": seg.transform.scale, "y": seg.transform.scale},
            "transform": {"x": seg.transform.x, "y": seg.transform.y},
            "flip": {"vertical": seg.transform.flip_v, "horizontal": seg.transform.flip_h},
        },
        "uniform_scale": {"on": True, "value": 1},
        "render_index": 1, "track_render_index": 1,
        "extra_material_refs": extra,
        "keyframe_refs": [], "common_keyframes": [],
        "caption_info": None, "desc": "", "offset": 0,
        "enable_adjust": True, "enable_adjust_mask": True,
        "enable_color_correct_adjust": False, "enable_color_curves": True,
        "enable_color_match_adjust": False, "enable_color_wheels": True,
        "enable_hsl": True, "enable_lut": True,
        "enable_smart_color_adjust": False, "enable_video_mask": True,
        "hdr_settings": {"mode": 1, "intensity": 1, "nits": 1000},
        "is_loop": False, "is_placeholder": False, "is_tone_modify": False,
        "reverse": False, "state": 0, "group_id": "", "template_id": "",
        "template_scene": "default", "track_attribute": 0,
        "raw_segment_id": "", "render_timerange": {"start": 0, "duration": 0},
        "cartoon": False, "intensifies_audio": False, "last_nonzero_volume": 1,
        "lyric_keyframes": None, "visible": seg.visible,
        "responsive_layout": {"enable": False, "target_follow": "",
                              "size_layout": 0, "horizontal_pos_layout": 0,
                              "vertical_pos_layout": 0},
    }


def _speed(sid: str, speed: float) -> dict:
    return {"id": sid, "type": "speed", "mode": 0, "speed": speed, "curve_speed": None}


def _scm(cid: str) -> dict:
    return {"id": cid, "type": "none", "audio_channel_mapping": 0, "is_config_open": False}


def _canvas(cid: str) -> dict:
    return {"id": cid, "type": "canvas_color", "color": "", "blur": 0.0,
            "album_image": "", "image": "", "image_id": "", "image_name": "",
            "source_platform": 0, "team_id": 0}


def _default_config() -> dict:
    return {
        "video_mute": False, "record_audio_last_index": 1,
        "extract_audio_last_index": 1, "original_sound_last_index": 1,
        "subtitle_recognition_id": "", "lyrics_recognition_id": "",
        "subtitle_sync": True, "lyrics_sync": True, "sticker_max_index": 1,
        "adjust_max_index": 1, "material_save_mode": 0, "maintrack_adsorb": False,
        "combination_max_index": 1, "multi_language_mode": "none",
        "multi_language_main": "none", "multi_language_current": "none",
        "export_range": None, "zoom_info_params": None,
        "subtitle_keywords_config": None, "subtitle_taskinfo": [],
        "lyrics_taskinfo": [], "attachment_info": [],
    }


def _platform() -> dict:
    return {
        "os": "windows", "os_version": "10.0", "app_version": "9.9.0",
        "app_source": "lv", "device_id": "", "hard_disk_id": "",
        "mac_address": "", "app_id": 3704,
    }


def _write_meta(draft_dir: str, name: str, duration: int) -> None:
    meta = {
        "draft_id": _uid(),
        "draft_name": name,
        "draft_fold_path": draft_dir.replace("\\", "/"),
        "draft_json_file": os.path.join(draft_dir, "draft_content.json").replace("\\", "/"),
        "draft_root_path": os.path.dirname(draft_dir).replace("\\", "/"),
        "draft_cover": "", "draft_timeline_materials_size": 0,
        "tm_duration": duration, "tm_draft_create": _now_us(),
        "tm_draft_modified": _now_us(), "tm_draft_removed": 0,
        "draft_type": "", "draft_is_cloud_temp_draft": False,
    }
    with open(os.path.join(draft_dir, "draft_meta_info.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False)


def _write_settings(draft_dir: str) -> None:
    d = os.path.join(draft_dir, "draft_settings")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "draft_settings"), "w", encoding="utf-8") as f:
        json.dump({"render_index_track_mode_on": True}, f, ensure_ascii=False)
