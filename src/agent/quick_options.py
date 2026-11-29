"""每轮回答末尾的快捷选项。

生成方式：主模型在回答末尾按固定标记输出 JSON 数组，后端流式解析并剥离，
既不额外调用模型，也不让标记出现在气泡里。

标记::

    <<<QUICK_OPTIONS>>>
    ["继续完成剩余步骤", "换一种实现方案"]
    <<<END_QUICK_OPTIONS>>>

流式过滤需要保留一小段尾部，避免标记被逐 token 提前吐出；标记后的内容
不会进入最终回答，也不会写进 done.content。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

START_MARKER = "<<<QUICK_OPTIONS>>>"
END_MARKER = "<<<END_QUICK_OPTIONS>>>"
MAX_OPTIONS = 4
MAX_OPTION_CHARS = 60

PROMPT_SECTION = (
    "\n\n## 快捷选项\n"
    "每次回答的最后追加一段结构化快捷选项，供前端渲染成可点击按钮。"
    "格式必须严格如下（用户不会看到这段标记）：\n"
    f"{START_MARKER}\n"
    '["继续完成剩余步骤", "换一种实现方案"]\n'
    f"{END_MARKER}\n"
    "- 2~4 条，每条不超过 30 个汉字，必须是一句可以直接发送的用户口吻指令。\n"
    "- 覆盖四类意图：追问细节、继续完成任务、按既定要求进入下一步、提供另一种方案。\n"
    "- 不要在正文里解释、复述或分段展示这段 JSON。\n"
    "- 若本轮只是闲聊或信息不足，也要给出 2 条自然可点的下一步。\n"
)


def _clean_option(text: str) -> str:
    value = str(text or "").strip()
    value = re.sub(r"^[\-\*\u2022\d]+[\.、）\)]\s*", "", value)
    value = value.strip().strip("\"'")
    return value[:MAX_OPTION_CHARS]


def normalize_options(raw: Any) -> list[str]:
    """把模型输出归一化成 2~4 条短选项。"""
    items: list[str] = []
    if isinstance(raw, list):
        items = [str(item) for item in raw]
    elif isinstance(raw, str):
        text = raw.strip()
        try:
            parsed = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            parsed = None
        if isinstance(parsed, list):
            items = [str(item) for item in parsed]
        else:
            items = re.split(r"[\n\r]+", text)
    cleaned: list[str] = []
    for item in items:
        value = _clean_option(item)
        if value and value not in cleaned:
            cleaned.append(value)
        if len(cleaned) >= MAX_OPTIONS:
            break
    return cleaned


def parse_options(raw: str) -> list[str]:
    """从标记块内部文本解析选项；无法解析时返回空列表。"""
    text = (raw or "").strip()
    if not text:
        return []
    # 去掉代码围栏，模型偶尔会把 JSON 包进 ```json。
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    # 半截 JSON（缺少结束方括号）不要按行解析，否则会把 "[\"..." 当成一条选项。
    if text.startswith("[") and not text.rstrip().endswith("]"):
        quoted = re.findall(r'"([^"]+)"|\'([^\']+)\'', text)
        flattened = [first or second for first, second in quoted]
        return normalize_options(flattened)
    options = normalize_options(text)
    return options


_BLOCK_RE = re.compile(
    re.escape(START_MARKER) + r".*?" + re.escape(END_MARKER),
    re.DOTALL,
)


def strip_marker_block(text: str) -> str:
    """从已落库正文中移除快捷选项标记块（历史回放兜底）。"""
    if not text or START_MARKER not in text:
        return text
    cleaned = _BLOCK_RE.sub("", text)
    # 只有起始标记没有结束标记时，截掉标记后的全部内容。
    index = cleaned.find(START_MARKER)
    if index >= 0:
        cleaned = cleaned[:index]
    return cleaned.rstrip()


class QuickOptionsStreamFilter:
    """流式剥离快捷选项标记，同时收集选项内容。"""

    def __init__(self) -> None:
        self._buffer = ""
        self._block = ""
        self._in_block = False
        self._closed = False
        self._options: list[str] = []

    def feed(self, text: str) -> str:
        """输入模型增量文本，返回可以立即展示的可见文本。"""
        if not text:
            return ""
        self._buffer += text
        visible: list[str] = []
        while True:
            if self._closed:
                visible.append(self._buffer)
                self._buffer = ""
                break
            if self._in_block:
                index = self._buffer.find(END_MARKER)
                if index < 0:
                    self._block += self._buffer
                    self._buffer = ""
                    break
                self._block += self._buffer[:index]
                self._buffer = self._buffer[index + len(END_MARKER) :]
                self._in_block = False
                self._closed = True
                self._options = parse_options(self._block)
                continue
            index = self._buffer.find(START_MARKER)
            if index >= 0:
                visible.append(self._buffer[:index])
                self._buffer = self._buffer[index + len(START_MARKER) :]
                self._in_block = True
                continue
            # 没有命中起始标记：保留可能构成标记前缀的尾部，其余照常输出。
            hold = len(START_MARKER) - 1
            if len(self._buffer) > hold:
                visible.append(self._buffer[:-hold])
                self._buffer = self._buffer[-hold:]
            break
        return "".join(visible)

    def flush_holdback(self) -> str:
        """在工具调用等明确边界前放行尾部保留文本。

        快捷标记只会出现在最终回答末尾；过程文本遇到工具调用时不应继续占用
        保留窗口，否则正文会排到工具卡片之后。
        """
        if self._in_block or self._closed:
            return ""
        text = self._buffer
        self._buffer = ""
        return text

    def finish(self) -> tuple[str, list[str]]:
        """结束本轮，返回剩余可见文本与解析出的选项。"""
        tail = ""
        if self._in_block:
            # 只有起始标记没有结束标记：整段视为标记块，避免漏出半截 JSON。
            self._block += self._buffer
            self._buffer = ""
            self._options = parse_options(self._block)
        elif not self._closed:
            tail = self._buffer
            self._buffer = ""
        else:
            tail = self._buffer
            self._buffer = ""
        return tail, self._options

    @property
    def options(self) -> list[str]:
        return list(self._options)

    def reset(self) -> None:
        """PDCA 重写草稿时同步清空过滤状态。"""
        self._buffer = ""
        self._block = ""
        self._in_block = False
        self._closed = False
        self._options = []


def _bigrams(text: str) -> set[str]:
    """中文按字二元组切分，用于版本摘要的粗匹配。"""
    compact = re.sub(r"\s+", "", text or "")
    return {compact[index : index + 2] for index in range(len(compact) - 1)}


def version_option(project_root: Path | None, user_text: str) -> str | None:
    """根据版本文档摘要与用户输入，生成一条更新版本文档的快捷选项。"""
    if project_root is None:
        return None
    try:
        from agent.project_files import list_version_docs
    except Exception:
        return None
    docs = list_version_docs(project_root)
    if not docs:
        return None
    user_grams = _bigrams(user_text)
    best: dict[str, Any] | None = None
    best_score = -1
    for doc in docs:
        grams = _bigrams(f"{doc.get('version', '')}{doc.get('title', '')}{doc.get('abstract', '')}")
        score = len(user_grams & grams)
        if score > best_score:
            best, best_score = doc, score
    target = best or docs[0]
    version = str(target.get("version") or "").strip()
    if len(docs) > 1 and best_score <= 0:
        # 无法判断当前版本时，按需求主动询问用户。
        return "更新版本文档，当前在做哪一版？"
    if version:
        return f"帮我更新 {version} 版本文档"
    return "帮我更新当前版本文档"


def merge_options(
    options: list[str], extra: str | None
) -> list[str]:
    """合并模型选项与确定性选项，去重并保持顺序。"""
    merged = list(options)
    if extra and extra not in merged:
        merged.append(extra)
    return merged[:MAX_OPTIONS]


__all__ = [
    "END_MARKER",
    "PROMPT_SECTION",
    "QuickOptionsStreamFilter",
    "START_MARKER",
    "merge_options",
    "normalize_options",
    "parse_options",
    "strip_marker_block",
    "version_option",
]
