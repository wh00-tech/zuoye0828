"""syntax-error —— 其他严重语法错误。error 级兜底规则。

仅当 assign-in-condition 与 unbalanced-bracket 均未命中时产出，
由编排层的优先级压制机制保证（见 orchestrator._suppress）。
"""
from __future__ import annotations

from ..engine.models import Channel, Issue
from ..engine.registry import register
from .base import Rule


@register
class SyntaxErrorRule(Rule):
    """AST 解析失败的兜底报告。"""

    name = "syntax-error"
    category = "语法严重错误"
    default_severity = "error"
    required_channels = Channel.ERRINFO
    description = "AST 解析失败的严重语法错误"

    def run(self) -> list[Issue]:
        err = self.ctx.parse_error
        if err is None:
            return []

        if err.kind == "indent":
            message = "缩进错误，代码块缩进不一致或不合法"
            suggestion = (
                "统一使用 4 个空格缩进，检查是否混用了制表符与空格"
            )
        else:
            message = "语法错误，无法解析"
            suggestion = "检查该行语法；参考解释器诊断信息定位问题"

        detail = err.raw_msg.strip()
        if detail:
            message = f"{message}（解释器诊断：{detail}）"

        return [self.report_at(
            err.lineno, err.offset,
            message=message, suggestion=suggestion,
            detector="parse-error", confidence="high",
        )]
