"""bare-except —— 使用裸 except: 未指定异常类型。warning 级。"""
from __future__ import annotations

from ..engine.registry import register
from .base import AstRule


@register
class BareExceptRule(AstRule):
    """visit_ExceptHandler，node.type is None 即命中。"""

    name = "bare-except"
    category = "规范"
    default_severity = "warning"
    description = "使用裸 except: 未指定异常类型"

    def visit_ExceptHandler(self, node) -> None:
        if node.type is None:
            self.add(self.report_node(
                node,
                message="建议指定捕获的异常类型",
                suggestion=(
                    "改为捕获具体异常，如 `except (IOError, OSError) as e:`；"
                    "若确需兜底，使用 `except Exception as e:` 并记录日志"
                ),
                detector="ast",
            ))
        # 必须继续下行，否则嵌套 try 内的裸 except 会漏检
        self.generic_visit(node)
