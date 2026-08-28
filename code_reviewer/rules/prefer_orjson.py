"""prefer-orjson —— 使用标准库 json 而非高性能 orjson。warning 级。

test_case_11 需检出 3 处：第 6 行 import json、第 11 行 json.loads、
第 16 行 json.dumps。用 AST 结构匹配（Call→Attribute→Name），
带别名跟踪（import json as j 后 j.loads 同样命中）。
"""
from __future__ import annotations

import ast

from ..engine.registry import register
from .base import AstRule

DEFAULT_METHODS = ("loads", "dumps", "load", "dump")


@register
class PreferOrjsonRule(AstRule):
    """三个挂载点：Import、ImportFrom、Call。"""

    name = "prefer-orjson"
    category = "性能"
    default_severity = "warning"
    description = "建议使用高性能的 orjson 替代标准库 json"

    def run(self):
        self.issues = []
        self._aliases: set[str] = set()
        self._methods = tuple(
            self.options.get("methods", DEFAULT_METHODS) or DEFAULT_METHODS
        )
        # 先扫一遍收集别名，再判断调用点，避免 import 在调用之后的情况
        for node in ast.walk(self.ctx.tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "json":
                        self._aliases.add(alias.asname or "json")
        self.visit(self.ctx.tree)
        return self.issues

    def visit_Import(self, node) -> None:
        for alias in node.names:
            if alias.name != "json":
                continue
            shown = f"import json as {alias.asname}" if alias.asname \
                else "import json"
            self.add(self.report_node(
                node,
                message=f"建议使用高性能的 orjson 替代标准库 json（{shown}）",
                suggestion="改为 `import orjson`，并按下方各调用点调整 API",
                symbol="json",
                detector="ast",
            ))
        self.generic_visit(node)

    def visit_ImportFrom(self, node) -> None:
        if node.module == "json":
            names = ", ".join(a.name for a in node.names)
            self.add(self.report_node(
                node,
                message=f"建议使用高性能的 orjson 替代标准库 json"
                        f"（from json import {names}）",
                suggestion="改为 `import orjson` 并调用 `orjson.loads/dumps`",
                symbol="json",
                detector="ast",
            ))
        self.generic_visit(node)

    def visit_Call(self, node) -> None:
        func = node.func
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            base = func.value.id
            method = func.attr
            if base in self._aliases and method in self._methods:
                self.add(self.report_node(
                    func,
                    message=f"建议使用 orjson.{method} 替代 json.{method}",
                    suggestion=self._suggest(method, node),
                    symbol=f"{base}.{method}",
                    detector="ast",
                ))
        self.generic_visit(node)

    @staticmethod
    def _suggest(method: str, call: ast.Call) -> str:
        """按 API 差异给出可操作建议。"""
        if method == "dumps":
            extra = []
            for kw in call.keywords:
                if kw.arg in ("ensure_ascii", "indent", "separators",
                              "sort_keys", "default"):
                    extra.append(kw.arg)
            tip = (
                "改为 `orjson.dumps(...)`，注意其返回 `bytes`，"
                "如需 str 请追加 `.decode(\"utf-8\")`"
            )
            if "ensure_ascii" in extra:
                tip += ("；orjson 默认输出 UTF-8，"
                        "`ensure_ascii=False` 无需保留（该参数不支持）")
            if "indent" in extra:
                tip += "；缩进请用 `option=orjson.OPT_INDENT_2`"
            if "sort_keys" in extra:
                tip += "；排序请用 `option=orjson.OPT_SORT_KEYS`"
            return tip
        if method == "loads":
            return ("改为 `orjson.loads(...)`，"
                    "接受 str 与 bytes，返回值语义一致")
        if method == "dump":
            return ("orjson 无 `dump`，改为 "
                    "`f.write(orjson.dumps(obj))`（需以二进制模式打开文件）")
        return ("orjson 无 `load`，改为 "
                "`orjson.loads(f.read())`")
