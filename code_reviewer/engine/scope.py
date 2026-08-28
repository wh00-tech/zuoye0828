"""作用域符号表。

undefined-variable 与 unused-variable 共用。
探针 4 已证实：少收录任何一类绑定就会在正例上误报——
  未收 import 绑定 → test_case_01 误报 List@21、orjson@32
  未收 except as   → test_case_02 误报 e@13
故此处必须穷尽 Python 的全部绑定形式。
"""
from __future__ import annotations

import ast
import builtins

from .annotations import names_in_annotation

BUILTIN_NAMES = set(dir(builtins)) | {
    "__file__", "__name__", "__doc__", "__all__", "__spec__",
    "__package__", "__loader__", "__builtins__", "__debug__",
    "WindowsError", "reveal_type", "reveal_locals",
}

# 触发动态特性时放弃该作用域的 undefined 判定
DYNAMIC_TRIGGERS = {"exec", "eval", "globals", "locals", "vars", "compile"}

FUNCTION_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


class Binding:
    """一次名字绑定。"""

    __slots__ = ("name", "line", "column", "kind", "read", "node")

    def __init__(self, name, line, column, kind, node=None):
        self.name = name
        self.line = line
        self.column = column
        self.kind = kind      # assign / param / import / except / with /
                              # for / comp / func / class / global / unpack
        self.read = False
        self.node = node

    @property
    def reportable_unused(self) -> bool:
        """是否纳入 unused-variable 检查。

        只报普通赋值：参数、import、for 目标、with/except 别名、
        解包成员、函数/类名均排除——它们未使用通常不是缺陷。
        """
        return self.kind == "assign" and not self.name.startswith("_")


class Scope:
    """单个作用域。"""

    def __init__(self, parent, kind, node=None):
        self.parent = parent
        self.kind = kind      # module / function / class / comprehension
        self.node = node
        self.bindings: dict[str, Binding] = {}
        self.declared_global: set[str] = set()
        self.declared_nonlocal: set[str] = set()
        self.unresolvable = False   # 出现 exec/eval/import * 时置位

    def bind(self, name, line, column, kind, node=None) -> None:
        """记录绑定。同名重复绑定保留首次位置（贴合"声明处"语义）。"""
        if name in ("_", "__"):
            return
        existing = self.bindings.get(name)
        if existing is None:
            self.bindings[name] = Binding(name, line, column, kind, node)
        elif existing.kind != "assign" and kind == "assign":
            existing.kind = "assign"

    def mark_read(self, name) -> bool:
        b = self.bindings.get(name)
        if b is not None:
            b.read = True
            return True
        return False


class ScopeTable:
    """作用域链查询接口。"""

    def __init__(self):
        self.module: Scope | None = None
        self.all: list[Scope] = []
        self.undefined: list[tuple[str, ast.AST]] = []

    def resolve(self, name: str, scope: Scope) -> bool:
        """沿作用域链上溯解析名字。

        跳过 class 作用域（Python 语义：类体不参与嵌套函数的名字解析），
        最外层回落到 builtins。
        """
        cur = scope
        first = True
        while cur is not None:
            if not first and cur.kind == "class":
                cur = cur.parent
                continue
            if name in cur.bindings:
                cur.bindings[name].read = True
                return True
            if name in cur.declared_global or name in cur.declared_nonlocal:
                return True
            cur = cur.parent
            first = False
        return name in BUILTIN_NAMES

    def is_dynamic(self, scope: Scope) -> bool:
        """当前作用域或任一祖先启用了动态特性。"""
        cur = scope
        while cur is not None:
            if cur.unresolvable:
                return True
            cur = cur.parent
        return False

    def unused_bindings(self) -> list[Binding]:
        """收集函数作用域内未读取的普通赋值。"""
        out = []
        for scope in self.all:
            if scope.kind != "function" or scope.unresolvable:
                continue
            for b in scope.bindings.values():
                if b.reportable_unused and not b.read:
                    if b.name in scope.declared_global:
                        continue
                    if b.name in scope.declared_nonlocal:
                        continue
                    out.append(b)
        return sorted(out, key=lambda b: (b.line, b.column))
