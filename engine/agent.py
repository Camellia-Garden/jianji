"""LLM 对话编排：接收用户消息 + 素材引用，驱动模型调用剪辑工具，直到出片。

兼容任意 OpenAI 兼容接口（自定义 base_url / api_key / model）。
"""
from __future__ import annotations

import json
import os
import uuid
from dataclasses import asdict, dataclass, field

from openai import OpenAI

from .agent_tools import EditSession, build_tools
from .model import Timeline

SYSTEM_PROMPT = """你是一个专业的视频剪辑助手，可以调用工具来真正地剪辑视频。

你的工作方式：
1. 用户会描述想要的成片，并把素材（视频/音频/图片）提供给你。
2. 你根据需求，按顺序调用工具：add_clip 加镜头、add_subtitle 加字幕、set_background 设背景、set_bgm 配乐、set_canvas 设画幅。
3. 普通视频默认不抠像；仅在用户明确要求或已确认是绿幕素材时使用chroma=true。背景和配乐根据用户要求设置。
4. 普通时间线剪辑完成后调用 render 出片；短剧批量任务使用process_episodes自身的后台导出。
5. 可以用 list_media 查看可用素材，用 get_status 查看当前进度。

要点：
- 先想清楚镜头顺序和每个镜头的字幕，再逐个 add_clip。
- 用户没说时长时保留完整素材，不擅自裁短。
- 字幕是可选功能，用户不需要时不要添加。对白字幕使用auto_subtitle_from识别真实台词，不编造；用户指定的标题文字可用add_subtitle。
- 所有成片字幕统一把逗号换成空格、其余标点去掉，保持台词和时间不变。普通剪辑也沿用当前字幕字体、字号、位置、描边和阴影设置。思源宋粗的字体名为Source Han Serif SC Bold。
- 全部镜头加完后调用 render。
- 用中文回复，简洁说明你做了什么。

不要问太多问题，用户已经给了素材和需求就直接干。"""

DRAMA_PROMPT = """\n用户已添加素材工作目录，可以通过list_media读取其中素材。若用户要求按集批量处理短剧，先scan_episodes，再process_episodes。
普通素材混剪、裁切、倍速、背景合成等仍用普通时间线工具，不强行按集处理。未命名分集的素材可以使用list_media和add_clip。
文件名的集数和镜头号决定顺序。不要默认抠绿幕、加渐变背景、将镜头裁成3秒或擅自删剧情。
扫描结论以最新 scan_episodes 的结构化结果为准。仅 conflicts 列出的同集同号文件属于重复冲突；unmatched 只表示解析器未识别，不能据此宣称缺失、重复或文件损坏。
镜头号不要求从1开始或连续，不同集可以使用相同镜头号；ready=true 的集可以按现有素材处理，不因编号有空档要求用户改名、补镜头或选择所谓修复方案。
报告冲突时引用 conflicts 中的具体集数、镜头号和文件名。当前工具不会改名或修改源视频，不得声称已执行这些动作。
process_episodes 已负责后台识别、字幕和导出；提交后立即告知任务已排队，不要调用普通 render，也不要声称已经完成。
读取、询问或预览素材时只扫描，不建任务。只有用户在对话里要求剪辑或导出时才调用 process_episodes。
集数以当前文字指令为准：明确指定就传 episodes；明确要求全部才传 all_episodes=true；“所选集数”或未点名的分集剪辑沿用设置中的 selected_episodes，调用时省略 episodes。如果没有勾选且指令未指定范围，先请用户说明，不能擅自提交全部。
配乐目录、音量、画幅、字幕样式、输出位置默认沿用当前配置；用户在对话中明确要求改变时，通过process_episodes参数覆盖。字幕内容来自语音识别，禁止编造台词。
工具提交任务成功后可以继续对话；查询后台任务用get_batch_status，以真实状态报告。"""


@dataclass
class ChatMessage:
    role: str
    content: str
    tool_calls: list = field(default_factory=list)
    tool_call_id: str = ""


class EditorAgent:
    def __init__(self, base_url: str, api_key: str, model: str,
                 media_dir: str | None = None,
                 width=1080, height=1920, fps=30, drama_tools=None):
        self.client = OpenAI(base_url=base_url, api_key=api_key or "sk-none")
        self.model = model
        self.session = EditSession(width, height, fps)
        self.session.media_dir = media_dir
        self.tools, self.dispatch = build_tools(self.session)
        self.base_tools, self.base_dispatch = list(self.tools), dict(self.dispatch)
        self.batch_state = {}
        self.history: list[dict] = [{"role": "system", "content": SYSTEM_PROMPT}]
        if drama_tools:
            schemas, dispatch = drama_tools
            self.tools.extend(schemas)
            self.dispatch.update(dispatch)
            self.history[0]["content"] += DRAMA_PROMPT
        self.last_render = None
        self.last_render_id = None
        self.render_outputs = {}

    def snapshot(self):
        return {
            'history': self.history[1:], 'timeline': asdict(self.session.tl),
            'cursor': self.session.cursor, 'bgm': self.session.bgm, 'bgm_volume': self.session.bgm_volume,
            'batch_state': self.batch_state, 'render_outputs': self.render_outputs,
            'last_render': self.last_render, 'last_render_id': self.last_render_id,
            'dialogue_reviews': self.session.dialogue_reviews,
        }

    def restore(self, data):
        if not data:
            return
        self.history[1:] = data['history']
        session = self.session
        session.tl = Timeline.from_snapshot(data['timeline'])
        tracks = {track.type: track for track in session.tl.tracks}
        session.vt, session.tt, session.at = (tracks[kind] for kind in ('video', 'text', 'audio'))
        session.cursor, session.bgm = data['cursor'], data['bgm']
        session.bgm_volume = data['bgm_volume']
        self.batch_state.update(data['batch_state'])
        self.render_outputs.update(data['render_outputs'])
        self.last_render, self.last_render_id = data['last_render'], data['last_render_id']
        session.dialogue_reviews = data.get('dialogue_reviews', [])

    def set_context(self, media_dir, drama_tools=None, options=None):
        """更新工具与当前配置，保留对话历史和已建立的时间线。"""
        self.session.media_dir = media_dir
        self.session.output_dir = (options or {}).get('output_dir', '')
        from .subtitle import normalize_style
        self.session.subtitle_style = normalize_style((options or {}).get('subtitle_style'))
        self.session.subtitle_options = {key: (options or {}).get(key) for key in ('model', 'language', 'glossary', 'corrections')}
        self.tools, self.dispatch = list(self.base_tools), dict(self.base_dispatch)
        prompt = SYSTEM_PROMPT
        if drama_tools:
            schemas, dispatch = drama_tools
            self.tools.extend(schemas)
            self.dispatch.update(dispatch)
            prompt += DRAMA_PROMPT
        prompt += '\n当前素材目录与默认设置（用户本轮明确要求优先）：\n' + json.dumps(
            {'directory': media_dir, 'options': options or {}}, ensure_ascii=False)
        self.history[0]['content'] = prompt

    def chat(self, user_text: str, media_refs: list[str] | None = None,
             on_event=None) -> dict:
        """处理一轮对话，返回 {reply, events, rendered}。"""
        events = []

        def emit(ev):
            events.append(ev)
            if on_event:
                on_event(ev)

        content = user_text
        if media_refs:
            content += "\n\n【本次引用的素材】\n" + "\n".join(f"- {m}" for m in media_refs)
        self.history.append({"role": "user", "content": content})

        rendered = None
        for _round in range(12):  # 最多 12 轮工具调用，防死循环
            resp = self.client.chat.completions.create(
                model=self.model,
                messages=self.history,
                tools=self.tools,
                tool_choice="auto",
                temperature=0.3,
            )
            msg = resp.choices[0].message

            # 记录助手消息
            asst = {"role": "assistant", "content": msg.content or ""}
            if msg.tool_calls:
                asst["tool_calls"] = [
                    {"id": tc.id, "type": "function",
                     "function": {"name": tc.function.name,
                                  "arguments": tc.function.arguments}}
                    for tc in msg.tool_calls
                ]
            self.history.append(asst)

            if not msg.tool_calls:
                emit({"type": "reply", "text": msg.content or ""})
                return {"reply": msg.content or "", "events": events, "rendered": rendered}

            # 执行工具
            for tc in msg.tool_calls:
                name = tc.function.name
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                emit({"type": "tool", "name": name, "args": args})
                fn = self.dispatch.get(name)
                if not fn:
                    result = json.dumps({"ok": False, "error": f"未知工具 {name}"})
                else:
                    try:
                        result = fn(args)
                    except Exception as e:  # noqa: BLE001
                        result = json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)
                emit({"type": "tool_result", "name": name, "result": result})
                if name == "render":
                    try:
                        r = json.loads(result)
                        if r.get("ok"):
                            rendered = r.get("message")
                            self.last_render = r.get('video_path')
                            if self.last_render:
                                self.last_render_id = uuid.uuid4().hex[:16]
                                self.render_outputs[self.last_render_id] = self.last_render
                    except Exception:
                        pass
                self.history.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": result,
                })

        return {"reply": "（工具调用轮次过多，已停止）", "events": events, "rendered": rendered}
