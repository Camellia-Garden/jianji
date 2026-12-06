"""让对话模型操作已经由用户添加的工作目录。"""
import json


def build_drama_tools(manager, project_id, defaults, session_state=None):
    defaults = dict(defaults)
    selected = defaults.pop('selected_episodes', None)
    if selected is not None and (not isinstance(selected, list) or any(type(n) is not int for n in selected)):
        raise ValueError('所选集数必须是整数列表')

    def tool(name, description, properties=None):
        return {"type": "function", "function": {"name": name, "description": description,
                "parameters": {"type": "object", "properties": properties or {}}}}

    schemas = [
        tool("scan_episodes", "重新扫描当前工作目录，返回实际集数、镜头文件名及重复冲突。镜头号不连续仍可处理，只有同一集同一镜头号重复才是冲突。"),
        tool("process_episodes", "提交短剧批量任务：按集排序拼接、识别同步字幕并逐集导出。立即返回任务号，后台继续。不要再调用普通 render。",
             {"episodes": {"type": "array", "items": {"type": "integer"}, "description": "对话明确指定的集数。省略时使用设置里已勾选的集数"},
              "all_episodes": {"type": "boolean", "description": "只有用户在对话中明确要求全部集数时才填 true，不能与 episodes 同时使用"},
              "subtitles": {"type": "boolean", "description": "是否识别字幕；不填沿用当前设置"},
              "burn_subtitles": {"type": "boolean", "description": "是否把字幕烧录到画面"},
              "canvas": {"type": "string", "enum": ["source", "9:16", "16:9", "1:1"]},
              "bgm_dir": {"type": "string", "description": "用户指定的本地配乐文件夹；空字符串为不配乐"},
              "bgm_ratio": {"type": "number", "minimum": 0, "maximum": 1, "description": "配乐相对白参考音量，40%填0.4"},
              "output_dir": {"type": "string", "description": "用户指定的成片输出文件夹"},
              "title": {"type": "string", "description": "任务名称"},
              "glossary": {"type": "string", "description": "本剧人名术语"},
              "corrections": {"type": "string", "description": "用户明确指定的错误词=正确词，每行一组"},
              "dialogue_correction": {"type": "boolean", "description": "是否对照设置中已导入的台词本校正字幕，默认沿用设置"},
              "subtitle_style": {"type": "object", "description": "只填写用户明确要修改的字幕样式，其他样式保持当前设置",
                  "properties": {"font_name": {"type": "string"}, "font_size_ratio": {"type": "number", "minimum": .01, "maximum": .35},
                    "position_x_ratio": {"type": "number"}, "position_y_ratio": {"type": "number"},
                    "color": {"type": "string"}, "outline_color": {"type": "string"}, "outline": {"type": "number"},
                    "shadow": {"type": "number"}, "bold": {"type": "boolean"}}, "additionalProperties": False},
              "mood": {"type": "string", "enum": ["", "紧张", "温柔", "欢乐", "悲伤"]}}),
        tool("get_batch_status", "查看此前批量任务的进度。",
             {"job_id": {"type": "string"}}),
    ]
    last = session_state if session_state is not None else {}

    def scan(args):
        p = manager.refresh_project(project_id)
        return json.dumps({"directory": p["directory"], "total_clips": p["total_clips"],
            "selected_episodes": selected, "episodes": [
            {"episode": e["episode"], "shots": [c["shot"] for c in e["clips"]],
             "count": e["count"], "clips": [{"shot": c["shot"], "name": c["name"]} for c in e["clips"]],
             "ready": e["ready"], "conflicts": e["conflicts"]} for e in p["episodes"]],
             "unmatched": p["unmatched"], "skipped": p["skipped"],
             "message": f"已重新扫描：{len(p['episodes'])} 集、{p['total_clips']} 个镜头；"
                        f"{sum(bool(e['conflicts']) for e in p['episodes'])} 集存在重复镜头号，"
                        f"{len(p['unmatched'])} 个视频命名未识别。"}, ensure_ascii=False)

    def process(args):
        opts = dict(defaults)
        for key in ("subtitles", "burn_subtitles", "canvas", "bgm_dir", "bgm_ratio", "output_dir", "title", "glossary", "corrections", "mood", "dialogue_correction"):
            if key in args: opts[key] = args[key]
        if 'subtitle_style' in args:
            opts['subtitle_style'] = {**opts.get('subtitle_style', {}), **args['subtitle_style']}
        episodes = args.get("episodes")
        all_requested = args.get('all_episodes') is True
        if episodes is not None and all_requested:
            raise ValueError('请指定集数列表或明确选择全部集数')
        if episodes is None:
            if all_requested or selected is None:  # 未携带勾选范围的旧客户端
                project = manager.refresh_project(project_id)
                episodes = [e['episode'] for e in project['episodes'] if e['ready']]
            else:
                episodes = selected
        if not isinstance(episodes, list) or any(type(n) is not int for n in episodes):
            raise ValueError('集数必须是整数列表')
        if not episodes:
            raise ValueError('没有指定可剪辑的集数，请在对话中指定、要求剪全部，或在剪辑设置中勾选集数')
        job = manager.create(project_id, episodes, opts)
        last['job_id'] = job["id"]
        numbers = [e['episode'] for e in job['episodes']]
        summary = '、'.join(map(str, numbers[:12])) + ('等' if len(numbers) > 12 else '')
        return json.dumps({"ok": True, "job_id": job["id"], "status": job["status"],
                           "episodes": numbers,
                           "message": f"已提交第 {summary} 集，共 {len(numbers)} 集。对话中会显示进度。"}, ensure_ascii=False)

    def status(args):
        job_id = args.get("job_id") or last.get('job_id')
        if not job_id:
            return json.dumps({'ok': False, 'error': '当前对话还没有提交任务，请提供任务号或先创建任务'}, ensure_ascii=False)
        job = manager.get(job_id)
        return json.dumps({"job_id": job['id'], "status": job["status"], "message": job["message"],
                           "episodes": [{"episode": e["episode"], "status": e["status"], "error": e["error"]}
                                        for e in job["episodes"]]}, ensure_ascii=False)

    return schemas, {"scan_episodes": scan, "process_episodes": process, "get_batch_status": status}
