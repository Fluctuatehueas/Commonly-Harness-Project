"""个人敏感信息检测。

只做确定性正则匹配，不调用模型；命中结果用于在回答下方给用户风险提示，
并把脱敏后的风险摘要写入消息元数据。检测范围：身份证号、银行卡号、
账户密码/口令、API Key、住址、手机号。

原则：
- 只在本地扫描，原文不出宿主；
- 提示里只给类别、数量与脱敏片段，绝不回显完整敏感值；
- 不阻断对话，命中只做提醒。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

try:  # PyYAML 是运行必需依赖；缺失时只跳过项目自定义规则。
    import yaml
except Exception:  # pragma: no cover - 仅在极端环境触发
    yaml = None  # type: ignore[assignment]


@dataclass(frozen=True)
class PrivacyPattern:
    """一条检测规则。"""

    category: str
    label: str
    pattern: re.Pattern[str]
    # 命中后是否需要用 Luhn 校验过滤（银行卡）。
    luhn: bool = False
    hint: str = ""


@dataclass
class PrivacyFinding:
    """单个类别的命中结果（已脱敏）。"""

    category: str
    label: str
    count: int
    samples: list[str] = field(default_factory=list)
    hint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "label": self.label,
            "count": self.count,
            "samples": list(self.samples),
            "hint": self.hint,
        }


# ------------------------------------------------------------
# 内置规则
# ------------------------------------------------------------

_PROVIDER_KEY = re.compile(
    r"\b(?:sk-[A-Za-z0-9_\-]{16,}|AKIA[0-9A-Z]{16}|"
    r"gh[pousr]_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9\-]{10,})\b"
)
_GENERIC_KEY = re.compile(
    r"(?i)\b(?:api[_\- ]?key|access[_\- ]?key|secret[_\- ]?key|"
    r"client[_\- ]?secret|token)\b\s*[:=：\s]\s*[\"']?([A-Za-z0-9_\-\.]{16,})"
)

BUILTIN_PATTERNS: tuple[PrivacyPattern, ...] = (
    PrivacyPattern(
        category="id_card",
        label="身份证号",
        pattern=re.compile(r"(?<![0-9A-Za-z])\d{17}[\dXx](?![0-9A-Za-z])"),
        hint="请确认是否需要在对话中保留真实身份证号，建议改用脱敏号码。",
    ),
    PrivacyPattern(
        category="bank_card",
        label="银行卡号",
        pattern=re.compile(r"(?<!\d)(?:\d[ -]?){15,19}\d(?!\d)"),
        luhn=True,
        hint="银行卡号属于强敏感信息，发送前请确认环境安全。",
    ),
    PrivacyPattern(
        category="api_key",
        label="API Key / 密钥",
        pattern=_PROVIDER_KEY,
        hint="密钥可能被日志或模型上下文记录，请尽快轮换。",
    ),
    PrivacyPattern(
        category="api_key",
        label="API Key / 密钥",
        pattern=_GENERIC_KEY,
        hint="密钥可能被日志或模型上下文记录，请尽快轮换。",
    ),
    PrivacyPattern(
        category="password",
        label="账户密码 / 口令",
        pattern=re.compile(
            r"(?i)(?:密码|口令|password|passwd|pwd)\s*[:：=]\s*\S{3,}"
        ),
        hint="不要向对话粘贴真实密码；如已粘贴，建议立即修改。",
    ),
    PrivacyPattern(
        category="address",
        label="住址",
        pattern=re.compile(
            r"[\u4e00-\u9fa5]{2,8}(?:省|自治区|市)"
            r"[\u4e00-\u9fa5]{0,12}(?:市|区|县)"
            r"[\u4e00-\u9fa5A-Za-z0-9]{0,24}"
            r"(?:路|街|大道|巷|村|小区|苑|号楼|栋|单元|室|号)"
        ),
        hint="住址可用于定位到具体个人，建议只提供到城市级别。",
    ),
    PrivacyPattern(
        category="phone",
        label="手机号",
        pattern=re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
        hint="手机号可关联到个人身份，建议改用脱敏号码。",
    ),
)


def _luhn_ok(value: str) -> bool:
    """银行卡 Luhn 校验，降低纯数字串的误报。"""
    digits = [int(char) for char in value if char.isdigit()]
    if not 12 <= len(digits) <= 19:
        return False
    checksum = 0
    parity = len(digits) % 2
    for index, digit in enumerate(digits):
        if index % 2 == parity:
            digit *= 2
            if digit > 9:
                digit -= 9
        checksum += digit
    return checksum % 10 == 0


def _mask(value: str, *, head: int = 3, tail: int = 2) -> str:
    """脱敏展示：只保留首尾少量字符。"""
    text = value.strip()
    if len(text) <= head + tail:
        return "*" * len(text)
    return f"{text[:head]}{'*' * max(2, len(text) - head - tail)}{text[-tail:]}"


def _find_matches(
    text: str, pattern: PrivacyPattern, *, limit: int = 3
) -> list[str]:
    """返回某个规则命中的脱敏样本。"""
    samples: list[str] = []
    for match in pattern.pattern.finditer(text):
        raw = match.group(0)
        if pattern.luhn and not _luhn_ok(raw):
            continue
        samples.append(_mask(raw))
        if len(samples) >= limit:
            break
    return samples


def scan_text(
    text: str,
    *,
    extra_patterns: Iterable[PrivacyPattern] = (),
) -> list[PrivacyFinding]:
    """扫描文本，返回按类别聚合的命中结果；无命中返回空列表。"""
    if not text or not text.strip():
        return []
    merged: dict[str, PrivacyFinding] = {}
    for item in (*BUILTIN_PATTERNS, *extra_patterns):
        samples = _find_matches(text, item)
        if not samples:
            continue
        existing = merged.get(item.category)
        if existing is None:
            merged[item.category] = PrivacyFinding(
                category=item.category,
                label=item.label,
                count=len(samples),
                samples=samples,
                hint=item.hint,
            )
        else:
            existing.count += len(samples)
            for sample in samples:
                if sample not in existing.samples and len(existing.samples) < 3:
                    existing.samples.append(sample)
    return list(merged.values())


def summarize(findings: list[PrivacyFinding]) -> dict[str, Any]:
    """把命中列表整理成前端可直接展示的风险摘要。"""
    if not findings:
        return {}
    return {
        "risk": True,
        "categories": [item.to_dict() for item in findings],
        "message": (
            "检测到本轮内容可能包含个人敏感信息（"
            + "、".join(item.label for item in findings)
            + "）。请注意防范泄露风险，避免在不可信环境继续传播。"
        ),
    }


# ------------------------------------------------------------
# 项目级自定义规则（.commonharness/limits 的 frontmatter）
# ------------------------------------------------------------


def _read_frontmatter(path: Path) -> dict[str, Any]:
    """读取 markdown 文件头部的 YAML frontmatter；失败返回空字典。"""
    if yaml is None:
        return {}
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return {}
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    raw = text[3:end]
    try:
        data = yaml.safe_load(raw)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def project_patterns(project_root: Path | None) -> list[PrivacyPattern]:
    """读取项目 ``.commonharness/limits/*.md`` 中声明的额外正则。

    frontmatter 约定::

        privacy_patterns:
          - label: 工号
            pattern: 'EMP-\\d{6}'
            hint: 内部工号不建议外发

    编译失败的单条规则会被跳过，不影响其它规则。
    """
    if project_root is None:
        return []
    limits_dir = Path(project_root) / ".commonharness" / "limits"
    if not limits_dir.is_dir():
        return []
    patterns: list[PrivacyPattern] = []
    for path in sorted(limits_dir.iterdir()):
        if not path.is_file() or path.suffix.lower() not in {".md", ".txt"}:
            continue
        data = _read_frontmatter(path)
        raw_items = data.get("privacy_patterns")
        if not isinstance(raw_items, list):
            continue
        for raw in raw_items:
            if isinstance(raw, str):
                label, pattern_text, hint = "自定义敏感信息", raw, ""
            elif isinstance(raw, dict):
                label = str(raw.get("label") or "自定义敏感信息")
                pattern_text = str(raw.get("pattern") or "")
                hint = str(raw.get("hint") or "")
            else:
                continue
            if not pattern_text:
                continue
            try:
                compiled = re.compile(pattern_text)
            except re.error:
                continue
            patterns.append(
                PrivacyPattern(
                    category=f"custom:{label}",
                    label=label,
                    pattern=compiled,
                    hint=hint,
                )
            )
    return patterns


def scan_with_project(
    text: str, project_root: Path | None
) -> list[PrivacyFinding]:
    """内置规则 + 项目自定义规则一起扫描。"""
    return scan_text(text, extra_patterns=project_patterns(project_root))


__all__ = [
    "BUILTIN_PATTERNS",
    "PrivacyFinding",
    "PrivacyPattern",
    "project_patterns",
    "scan_text",
    "scan_with_project",
    "summarize",
]
