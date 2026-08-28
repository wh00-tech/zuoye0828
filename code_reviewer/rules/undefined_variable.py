"""undefined-variable —— 引用未定义的变量。error 级红线规则。

依赖两阶段作用域表（ScopeBuilder + ReferenceResolver）。
锚点为 Name 节点本身，而非外层 Assign——test_case_05 的
`total = subtotal - discount + tax_rate` 中，报告位置必须是
tax_rate 所在列，不是 total。
"""
from __future__ import annotations

from ..engine.models import Channel, Issue
from ..engine.registry import register
from .base import Rule


@register
class UndefinedVariableRule(Rule):
    """从作用域表读取未解析引用。"""

    name = "undefined-variable"
    category = "逻辑"
    default_severity = "error"
    required_channels = Channel.AST
    description = "引用了未定义的变量"

    def run(self) -> list[Issue]:
        table = self.ctx.scope_table
        if table is None:
            return []

        allow = set(self.options.get("allowed_names", []) or [])
        issues: list[Issue] = []
        seen: set[tuple[str, int, int]] = set()

        for name, node in table.undefined:
            if name in allow:
                continue
            key = (name, node.lineno, node.col_offset)
            if key in seen:
                continue
            seen.add(key)
            issues.append(self.report_node(
                node,
                message=f"引用了未定义的变量 `{name}`",
                suggestion=(
                    f"检查 `{name}` 是否拼写错误；"
                    f"若为预期变量，请在使用前完成赋值、"
                    f"作为函数参数传入或正确导入"
                ),
                symbol=name,
                detector="ast",
            ))
        return issues
