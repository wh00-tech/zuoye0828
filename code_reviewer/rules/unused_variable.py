"""unused-variable —— 变量声明后未被使用。warning 级。

只报函数作用域内的普通赋值。排除项见 Binding.reportable_unused：
参数、import、for 目标、with/except 别名、解包成员、函数/类名、
下划线前缀名、global/nonlocal 声明名。

模块级变量不报——test_case_04 第 21-23 行的 data/output 是模块级，
标答未列，报了就是误报。
"""
from __future__ import annotations

from ..engine.models import Channel, Issue
from ..engine.registry import register
from .base import Rule


@register
class UnusedVariableRule(Rule):
    """从作用域表读取未读绑定。"""

    name = "unused-variable"
    category = "规范"
    default_severity = "warning"
    required_channels = Channel.AST
    description = "变量声明或赋值后从未被引用"

    def run(self) -> list[Issue]:
        table = self.ctx.scope_table
        if table is None:
            return []

        ignore = set(self.options.get("ignore_names", []) or [])
        prefixes = tuple(self.options.get("ignore_prefixes", ["_"]) or ["_"])

        issues: list[Issue] = []
        for b in table.unused_bindings():
            if b.name in ignore or b.name.startswith(prefixes):
                continue
            issues.append(self.report_at(
                b.line, b.column + 1,
                message=f"变量 `{b.name}` 声明后未被使用",
                suggestion=(
                    f"删除冗余的 `{b.name}`；"
                    f"若为占位或后续待用，可改名为 `_{b.name}` 以示意图"
                ),
                symbol=b.name,
                detector="ast",
            ))
        return issues
