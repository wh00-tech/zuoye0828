"""unbalanced-bracket —— 括号不匹配。error 级红线规则。

test_case_08 的 f-string 缺闭合 `}` 会导致 tokenize 也失败
（TokenError("f-string: expecting '}'", (8, 34))），此时既无 AST
也无 token 流，只能依赖解析错误元数据 + 字符级括号栈。
"""
from __future__ import annotations

from ..engine.brackets import find_bracket_defect
from ..engine.models import Channel, Issue
from ..engine.registry import register
from .base import Rule

CLOSE_NAME = {")": "`)`", "]": "`]`", "}": "`}`"}


@register
class UnbalancedBracketRule(Rule):
    """判据 1：f-string 花括号缺失；判据 2：字符级括号配对。"""

    name = "unbalanced-bracket"
    category = "语法严重错误"
    default_severity = "error"
    required_channels = Channel.ERRINFO
    description = "括号不匹配或缺少闭合符号"

    def run(self) -> list[Issue]:
        err = self.ctx.parse_error
        if err is None:
            return []

        # 判据 1：CPython 明确诊断为 f-string 花括号问题
        if err.kind == "fstring_brace":
            return [self.report_at(
                err.lineno, err.offset,
                message="括号不匹配，缺少闭合的 `}`",
                suggestion="补齐 f-string 占位符的闭合花括号 `}`，"
                           "例如 `f\"{name}\"`",
                detector="parse-error", confidence="high",
            )]

        # 判据 2：字符级括号配对状态机
        defect = find_bracket_defect(self.ctx.source)
        if defect is not None:
            expect = CLOSE_NAME.get(defect.expect, f"`{defect.expect}`")
            if defect.kind == "unexpected_close":
                msg = f"括号不匹配，出现多余的 `{defect.bracket}`"
                fix = f"删除多余的 `{defect.bracket}`，或补齐对应的开括号"
            elif defect.kind == "mismatch":
                msg = f"括号不匹配，`{defect.bracket}` 的闭合符号类型不一致"
                fix = f"将闭合符号改为 {expect}"
            else:
                msg = f"括号不匹配，缺少闭合的 {expect}"
                fix = f"为第 {defect.line} 行的 `{defect.bracket}` 补齐 {expect}"
            return [self.report_at(
                defect.line, defect.column,
                message=msg, suggestion=fix,
                detector="bracket-matcher", confidence="high",
            )]

        return []
