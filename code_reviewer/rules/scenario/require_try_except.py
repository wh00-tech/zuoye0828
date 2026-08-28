"""场景 checker：关键函数必须包含异常处理。

作为"场景可扩展"的第二个示例，默认 enabled: false。
"""
from __future__ import annotations

import ast

from ...engine.registry import register_checker
from ..base import ScenarioChecker


@register_checker("function_requires_try")
class FunctionRequiresTryChecker(ScenarioChecker):
    """匹配前缀的函数体内必须出现 try/except。"""

    def check_function(self, node, rule) -> list:
        prefixes = tuple(self.config.get("apply_to_prefixes", ()) or ())
        if prefixes and not node.name.startswith(prefixes):
            return []
        min_lines = int(self.config.get("min_body_lines", 1))
        if len(node.body) < min_lines:
            return []

        for sub in ast.walk(node):
            if isinstance(sub, ast.Try):
                return []

        return [rule.report_at(
            node.lineno, node.col_offset + 1,
            message=self.config.get(
                "message", f"当前场景要求函数 `{node.name}` 包含异常处理"
            ),
            suggestion=(
                "在函数体内加入 `try/except` 并捕获具体异常类型，"
                "记录日志后返回安全默认值"
            ),
            symbol=node.name,
            detector="ast",
            sub_rule=self.checker_id,
        )]
