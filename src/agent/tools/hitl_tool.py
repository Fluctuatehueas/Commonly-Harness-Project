"""需要人工补充信息或做选择时使用的 Human-in-the-Loop 工具。

统一产出 ``HitlRequest``；接入方渲染表单/选项后通过中断恢复载荷
回传 ``HitlResponse``。
"""

from __future__ import annotations

import json
import logging
from typing import Any

from langchain_core.tools import tool
from langgraph.config import get_config
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from agent.hitl import (
    HitlField,
    HitlOption,
    HitlQuestion,
    build_choice_request,
    build_information_request,
    interrupt_payload,
    parse_hitl_response,
    response_text,
    stable_hitl_id,
)


logger = logging.getLogger(__name__)

# key -> 当前活动 HITL ID；用于阻止同一次运行里并行产生多个人工介入。
_ACTIVE_HITL: dict[str, str] = {}


def _parse_fields(raw: str) -> list[HitlField]:
    """解析可选的 fields_json；非法输入静默退化为单字段表单。"""
    if not raw.strip():
        return []
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(value, list):
        return []
    fields: list[HitlField] = []
    for item in value:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        try:
            fields.append(HitlField(**item))
        except (TypeError, ValueError):
            continue
    return fields


def _thread_id() -> str:
    try:
        config = get_config() or {}
    except Exception:
        return ""
    return str((config.get("configurable") or {}).get("thread_id") or "")


def _resume(request: Any, *, name: str, instruction: str) -> str:
    """统一处理一次人工介入，并保证同一会话同一时刻只有一个活动请求。"""
    thread_id = _thread_id() or "default"
    key = thread_id
    stable_id = stable_hitl_id(thread_id, name, instruction)
    request.hitl_id = stable_id

    active = _ACTIVE_HITL.get(key)
    if active and active != stable_id:
        return json.dumps(
            {
                "ok": False,
                "error": {
                    "code": "HITL_IN_PROGRESS",
                    "message": "当前会话已有待处理的人工介入",
                    "hint": "请先完成现有的 HITL 请求，再继续后续工具调用。",
                },
            },
            ensure_ascii=False,
        )

    _ACTIVE_HITL[key] = stable_id
    response = parse_hitl_response(interrupt(interrupt_payload(request)))
    _ACTIVE_HITL.pop(key, None)

    if response.hitl_id and response.hitl_id != request.hitl_id:
        logger.warning(
            "HITL hitl_id 不匹配：expected=%s got=%s，按当前中断继续",
            request.hitl_id,
            response.hitl_id,
        )
    return response_text(response)


@tool
def request_additional_info(
    information_needed: str,
    context: str = "",
    fields_json: str = "",
) -> str:
    """暂停当前任务，要求用户补充继续执行所需的信息。

    任何会话、任何时刻都可调用；不需要先命中任务流。信息缺失且会影响结果时优先用它，
    不要在回答正文里反问，也不要让用户另起一条消息补充。

    Args:
        information_needed: 需要用户补充的内容及原因。
        context: 可选的已知上下文，帮助用户判断如何补充。
        fields_json: 可选的多字段表单定义（JSON 数组），
            元素形如 {"name":"sceneName","label":"场景名","type":"text","required":true}。
            留空时生成一个必填文本域。

    Returns:
        会话恢复时由前端提交的 JSON 文本。
    """
    request = build_information_request(
        title="需要补充信息",
        description=information_needed,
        fields=_parse_fields(fields_json),
        metadata={"context": context},
    )
    return _resume(
        request,
        name="request_additional_info",
        instruction=f"{information_needed}|{context}|{fields_json}",
    )


class ChoiceOptionInput(BaseModel):
    """推荐选项。"""

    value: str = Field(description="选项值，提交时原样回传")
    label: str = Field(description="展示给用户的文本")
    description: str = Field(default="", description="选项说明")
    recommended: bool = Field(default=False, description="是否为推荐项")


class QuestionInput(BaseModel):
    """一张答题卡：一个问题及其选项。"""

    id: str = Field(
        default="",
        description="稳定的问题 ID（如 language、scope），便于回读答案；留空按 q1、q2 生成",
    )
    question: str = Field(description="需要用户决定的问题")
    options: list[ChoiceOptionInput] = Field(description="2-5 个候选选项")
    allow_multiple: bool = Field(default=False, description="是否允许多选")
    allow_free_text: bool = Field(default=True, description="是否允许补充自由文本")
    required: bool = Field(default=True, description="是否必须作答")


class UserChoiceInput(BaseModel):
    """推荐选项请求：单问题用 question/options，多问题用 questions。"""

    question: str = Field(
        default="",
        description="单问题模式的问题文本；使用 questions 时可留空",
    )
    options: list[ChoiceOptionInput] = Field(
        default_factory=list,
        description="单问题模式的 2-5 个候选方案；使用 questions 时可留空",
    )
    questions: list[QuestionInput] = Field(
        default_factory=list,
        description="多问题模式：一次提交多张答题卡，每题可独立设置单选/多选",
    )
    allow_multiple: bool = Field(default=False, description="单问题模式下是否允许多选")
    allow_free_text: bool = Field(default=True, description="单问题模式下是否允许补充自由文本")
    context: str = Field(default="", description="可选上下文")


@tool(args_schema=UserChoiceInput)
def request_user_choice(
    question: str = "",
    options: list[ChoiceOptionInput] | None = None,
    questions: list[QuestionInput] | None = None,
    allow_multiple: bool = False,
    allow_free_text: bool = True,
    context: str = "",
) -> str:
    """暂停任务，给用户一组推荐选项供其选择（可附带自由文本）。

    任何会话、任何时刻都可调用；不需要先命中任务流。单问题时用 question/options；
    需要一次确认多个独立问题时，用 questions 传入多张答题卡（每题可单独单选/多选），
    用户填写完整答卷后统一返回，避免多轮往返。问题数量由你根据任务需要决定。
    """
    single_options = [
        HitlOption(
            value=item.value,
            label=item.label,
            description=item.description,
            recommended=item.recommended,
        )
        for item in (options or [])
    ]

    # 多问题模式：规范化 ID，保证同一请求在中断重放后仍然稳定。
    normalized: list[HitlQuestion] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(questions or []):
        text = str(item.question or "").strip()
        if not text:
            continue
        question_id = str(item.id or f"q{index + 1}").strip() or f"q{index + 1}"
        if question_id in seen_ids:
            question_id = f"{question_id}-{index + 1}"
        seen_ids.add(question_id)
        normalized.append(
            HitlQuestion(
                id=question_id,
                question=text,
                options=[
                    HitlOption(
                        value=choice.value,
                        label=choice.label,
                        description=choice.description,
                        recommended=choice.recommended,
                    )
                    for choice in item.options
                ],
                allow_multiple=item.allow_multiple,
                allow_free_text=item.allow_free_text,
                required=item.required,
            )
        )

    if normalized:
        request = build_choice_request(
            title="需要你选择",
            description=question or "请完成下面的问题",
            options=[],
            questions=normalized,
            allow_free_text=any(item.allow_free_text for item in normalized),
            metadata={"context": context},
        )
        instruction = (
            f"{json.dumps([item.model_dump() for item in normalized], ensure_ascii=False, sort_keys=True)}"
            f"|{context}"
        )
        return _resume(request, name="request_user_choice", instruction=instruction)

    if not question.strip() and not single_options:
        return json.dumps(
            {
                "ok": False,
                "error": {
                    "code": "EMPTY_QUESTION",
                    "message": "至少需要一个问题（question）或一个候选项（options）",
                },
            },
            ensure_ascii=False,
        )

    request = build_choice_request(
        title="需要你选择",
        description=question,
        options=single_options,
        allow_multiple=allow_multiple,
        allow_free_text=allow_free_text,
        metadata={"context": context},
    )
    return _resume(
        request,
        name="request_user_choice",
        instruction=(
            f"{question}|"
            f"{json.dumps([item.model_dump() for item in single_options], ensure_ascii=False)}|"
            f"{context}"
        ),
    )


__all__ = ["request_additional_info", "request_user_choice"]
