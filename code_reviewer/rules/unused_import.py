"""unused-import —— 导入的模块/符号未被使用。info 级。

两个必须处理的点：
1. 注解引用（含字符串注解，补丁 2）——test_case_06 的
   `from typing import List` 只在 `-> List[str]` 中使用，
   不遍历注解就会误报。
2. test_case_09 第 8 行 `import math` 确实未使用，标答遗漏了这条。
   按 PRD 裁定 4 补充检出，并标记 baseline_gap=true。
"""
from __future__ import annotations

import ast

from ..engine.models import Channel, Issue
from ..engine.registry import register
from .base import Rule


@register
class UnusedImportRule(Rule):
    """收集 import 绑定，与全文引用集合做差。"""

    name = "unused-import"
    category = "规范"
    default_severity = "info"
    required_channels = Channel.AST
    description = "导入的模块或符号未被使用"

    def run(self) -> list[Issue]:
        tree = self.ctx.tree
        if tree is None:
            return []

        # __init__.py 的 import 通常是对外重导出，不报
        if self.ctx.path.replace("\\", "/").endswith("__init__.py"):
            return []

        imports = self._collect_imports(tree)
        if not imports:
            return []

        used = self._collect_used(tree)
        exported = self._collect_all_exports(tree)
        ignore = set(self.options.get("ignore_modules", []) or [])
        gaps = self._gap_symbols()

        issues: list[Issue] = []
        for name, (line, col, is_from, module) in sorted(
            imports.items(), key=lambda kv: (kv[1][0], kv[1][1])
        ):
            if name in used or name in exported or name in ignore:
                continue
            # __future__ 导入是编译指令，永不"被使用"
            if module == "__future__":
                continue
            label = f"{module}.{name}" if is_from and module else name
            issues.append(self.report_at(
                line, col + 1,
                message=f"导入的 `{name}` 未被使用",
                suggestion=(
                    f"删除未使用的导入 `{label}`；"
                    f"若仅用于类型注解，可置于 `if TYPE_CHECKING:` 块内"
                ),
                symbol=name,
                detector="ast",
                baseline_gap=name in gaps,
            ))
        return issues

    def _gap_symbols(self) -> set[str]:
        """当前文件在配置中登记的标答遗漏符号。"""
        import os

        basename = os.path.basename(self.ctx.path)
        out: set[str] = set()
        for spec in self.options.get("baseline_gaps", []) or []:
            if isinstance(spec, dict) and spec.get("file") == basename:
                sym = spec.get("symbol")
                if sym:
                    out.add(sym)
        return out

    @staticmethod
    def _collect_imports(tree) -> dict:
        """name → (line, col, is_from, module)。"""
        out: dict[str, tuple] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    # import a.b.c 绑定顶层名 a；import a.b as ab 绑定 ab
                    name = alias.asname or alias.name.split(".")[0]
                    out.setdefault(
                        name, (node.lineno, node.col_offset, False, alias.name)
                    )
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    name = alias.asname or alias.name
                    out.setdefault(
                        name,
                        (node.lineno, node.col_offset, True, node.module or "")
                    )
        return out

    @staticmethod
    def _collect_used(tree) -> set[str]:
        """全文被引用的名字集合，含注解与字符串注解。"""
        from ..engine.annotations import names_in_annotation

        used: set[str] = set()

        for node in ast.walk(tree):
            # 普通引用
            if isinstance(node, ast.Name):
                used.add(node.id)
            elif isinstance(node, ast.Attribute):
                cur: ast.AST = node
                while isinstance(cur, ast.Attribute):
                    cur = cur.value
                if isinstance(cur, ast.Name):
                    used.add(cur.id)
            # 注解：函数参数 / 返回值 / 变量注解
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for arg in _all_args(node.args):
                    used |= names_in_annotation(arg.annotation)
                used |= names_in_annotation(node.returns)
            elif isinstance(node, ast.AnnAssign):
                used |= names_in_annotation(node.annotation)
            # 字符串形式的类型引用：cast("User", x) / TypeVar bound
            elif isinstance(node, ast.Call):
                fname = (
                    node.func.id if isinstance(node.func, ast.Name)
                    else (node.func.attr
                          if isinstance(node.func, ast.Attribute) else None)
                )
                if fname in ("cast", "TypeVar", "NewType"):
                    for arg in list(node.args) + [k.value for k in node.keywords]:
                        if isinstance(arg, ast.Constant) and isinstance(
                            arg.value, str
                        ):
                            from ..engine.annotations import names_in_string
                            used |= names_in_string(arg.value)
        return used

    @staticmethod
    def _collect_all_exports(tree) -> set[str]:
        """__all__ 中列出的名字视为已使用。"""
        out: set[str] = set()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign):
                continue
            for t in node.targets:
                if isinstance(t, ast.Name) and t.id == "__all__":
                    if isinstance(node.value, (ast.List, ast.Tuple, ast.Set)):
                        for el in node.value.elts:
                            if isinstance(el, ast.Constant) and isinstance(
                                el.value, str
                            ):
                                out.add(el.value)
        return out


def _all_args(args: ast.arguments) -> list:
    out = list(getattr(args, "posonlyargs", []) or [])
    out += list(args.args) + list(args.kwonlyargs)
    if args.vararg:
        out.append(args.vararg)
    if args.kwarg:
        out.append(args.kwarg)
    return out
