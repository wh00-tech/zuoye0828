"""核心数据模型。

所有规则统一产出 Issue；解析层统一产出 ParseResult。
Issue 的字段顺序即 JSON 报告的键顺序，保持稳定以便 diff。
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from typing import Any


class Severity(str, enum.Enum):
    """严重程度。值同时用作 JSON 输出与配置文件字面量。"""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"

    @property
    def rank(self) -> int:
        """排序权重，error 最前。"""
        return {"error": 0, "warning": 1, "info": 2}[self.value]

    @classmethod
    def parse(cls, raw: str) -> "Severity":
        try:
            return cls(str(raw).strip().lower())
        except ValueError as exc:
            raise ValueError(
                f"非法 severity: {raw!r}，可选 error/warning/info"
            ) from exc


class Channel(enum.Flag):
    """文件可用的解析通道，位标志。

    二值 parse_status 无法表达真实情况，实测三种组合：
      test_case_01  AST | TOKEN | RAW            （完全可解析）
      test_case_03  TOKEN | RAW | ERRINFO        （AST 失败，词法成功）
      test_case_08  RAW | ERRINFO                （AST 与词法均失败）
    规则声明 required_channels，调度器按位与筛选。
    """

    NONE = 0
    RAW = enum.auto()      # 源文本，永远可用
    TOKEN = enum.auto()    # tokenize 成功
    AST = enum.auto()      # ast.parse 成功
    ERRINFO = enum.auto()  # 存在结构化解析错误信息

    def covers(self, required: "Channel") -> bool:
        """当前可用通道是否覆盖规则要求的全部通道。"""
        return (self & required) == required


@dataclass(frozen=True)
class ParseErrorInfo:
    """归一化的解析错误信息。

    kind 由结构特征判定，不解析 CPython 的 msg 文本——
    该文本随版本变化（3.14 报 "Maybe you meant '=='"，3.8 只报 "invalid syntax"）。
    """

    kind: str          # fstring_brace / bracket / indent / generic
    lineno: int
    offset: int
    raw_msg: str
    text: str | None = None
    exc_type: str = "SyntaxError"


@dataclass(frozen=True)
class Issue:
    """单条评审问题。

    line/severity/rule/message/suggestion 为硬性必填字段，
    对应作业要求"对每个问题给出：所在行号、严重程度、规则名称、
    问题描述和修复建议"。构造期校验，缺失即抛错。
    """

    rule: str
    category: str
    severity: Severity
    line: int
    message: str
    suggestion: str
    column: int | None = None
    end_line: int | None = None
    end_column: int | None = None
    symbol: str | None = None
    snippet: str | None = None
    detector: str = "ast"
    confidence: str = "high"
    sub_rule: str | None = None
    baseline_gap: bool = False

    def __post_init__(self) -> None:
        missing = [
            n for n in ("rule", "message", "suggestion")
            if not str(getattr(self, n) or "").strip()
        ]
        if missing:
            raise ValueError(f"Issue 缺少必填字段: {', '.join(missing)}")
        if not isinstance(self.line, int) or self.line < 1:
            raise ValueError(f"Issue.line 必须为正整数，得到 {self.line!r}")
        if not isinstance(self.severity, Severity):
            raise TypeError("Issue.severity 必须为 Severity 枚举")

    @property
    def dedup_key(self) -> tuple:
        """去重键：同规则同位置同符号视为一条。"""
        return (self.rule, self.sub_rule, self.line, self.column, self.symbol)

    @property
    def sort_key(self) -> tuple:
        return (self.line, self.column or 0, self.severity.rank, self.rule)

    def to_dict(self) -> dict[str, Any]:
        """键顺序固定，便于报告 diff 与人工阅读。"""
        data: dict[str, Any] = {
            "rule": self.rule,
            "category": self.category,
            "severity": self.severity.value,
            "line": self.line,
            "column": self.column,
            "end_line": self.end_line,
            "end_column": self.end_column,
            "symbol": self.symbol,
            "message": self.message,
            "suggestion": self.suggestion,
            "snippet": self.snippet,
            "detector": self.detector,
            "confidence": self.confidence,
        }
        if self.sub_rule:
            data["sub_rule"] = self.sub_rule
        if self.baseline_gap:
            data["baseline_gap"] = True
        return data


@dataclass
class ToolError:
    """规则执行期异常，降级为报告条目而非中断评审。"""

    rule: str
    error_type: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "error_type": self.error_type,
            "message": self.message,
        }


@dataclass
class ReviewContext:
    """单文件评审上下文，贯穿解析层与规则层。"""

    path: str
    source: str
    lines: list[str] = field(default_factory=list)
    tree: Any = None
    tokens: list[Any] = field(default_factory=list)
    parse_error: ParseErrorInfo | None = None
    channels: Channel = Channel.RAW
    scenario: str = "general"
    config: dict[str, Any] = field(default_factory=dict)
    scope_table: Any = None

    def line_text(self, lineno: int) -> str | None:
        """取指定行原文（1-based），越界返回 None。"""
        if 1 <= lineno <= len(self.lines):
            return self.lines[lineno - 1].rstrip("\n")
        return None

    @property
    def parse_status(self) -> str:
        """兼容字段：供 JSON 报告展示。"""
        if Channel.AST in self.channels:
            return "ok"
        if Channel.TOKEN in self.channels:
            return "syntax_error"
        return "unparsable"
