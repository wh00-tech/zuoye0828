"""阶段 2：引用解析。

在 ScopeBuilder 建好符号表后，重走一遍 AST，对每个 Load 型 Name
做作用域链解析，未命中且作用域非动态则记为未定义引用。

必须与 ScopeBuilder 走完全一致的作用域进出顺序，否则查询会落在错误的
作用域上。故两者的作用域推进逻辑保持镜像结构。
"""
from __future__ import annotations

import ast

from .annotations import names_in_annotation
from .scope import Scope, ScopeTable


class ReferenceResolver(ast.NodeVisitor):
    """遍历引用点，填充 table.undefined 并标记 binding.read。"""

    def __init__(self, table: ScopeTable):
        self.table = table
        self.scope_iter = iter(table.all)
        self.current: Scope | None = None
        self._stack: list[Scope] = []

    def run(self, tree: ast.Module) -> ScopeTable:
        self.current = self.table.module
        self._stack = [self.current]
        # 作用域按创建顺序排队，遍历时按序取用
        self._queue = [s for s in self.table.all if s is not self.table.module]
        self._qi = 0
        for stmt in tree.body:
            self.visit(stmt)
        return self.table

    # ---------- 作用域同步 ----------

    def _enter(self, node) -> None:
        """取下一个匹配该 node 的作用域。"""
        while self._qi < len(self._queue):
            scope = self._queue[self._qi]
            self._qi += 1
            if scope.node is node:
                self._stack.append(scope)
                self.current = scope
                return
        # 未找到（理论不应发生）：复用当前作用域，避免崩溃
        self._stack.append(self.current)

    def _exit(self) -> None:
        self._stack.pop()
        self.current = self._stack[-1]

    # ---------- 引用点 ----------

    def visit_Name(self, node) -> None:
        if isinstance(node.ctx, ast.Load):
            self._read(node.id, node)
        elif isinstance(node.ctx, ast.Del):
            self._read(node.id, node)

    def _read(self, name: str, node) -> None:
        if self.table.resolve(name, self.current):
            return
        if self.table.is_dynamic(self.current):
            return
        self.table.undefined.append((name, node))

    def visit_Attribute(self, node) -> None:
        self.visit(node.value)

    # ---------- 注解：字符串注解也算引用（补丁 2） ----------

    def _consume_annotation(self, ann) -> None:
        if ann is None:
            return
        for name in names_in_annotation(ann):
            # 注解引用不产生 undefined 报告（可能是前向引用），
            # 只用于标记 import 已被使用
            self.table.resolve(name, self.current)

    # ---------- 函数 / 类 ----------

    def visit_FunctionDef(self, node) -> None:
        self._function(node)

    def visit_AsyncFunctionDef(self, node) -> None:
        self._function(node)

    def _function(self, node) -> None:
        for dec in node.decorator_list:
            self.visit(dec)
        for d in list(node.args.defaults) + [
            k for k in node.args.kw_defaults if k is not None
        ]:
            self.visit(d)
        for arg in self._all_args(node.args):
            self._consume_annotation(arg.annotation)
        self._consume_annotation(node.returns)

        self._enter(node)
        for stmt in node.body:
            self.visit(stmt)
        self._exit()

    def visit_Lambda(self, node) -> None:
        for d in list(node.args.defaults) + [
            k for k in node.args.kw_defaults if k is not None
        ]:
            self.visit(d)
        self._enter(node)
        self.visit(node.body)
        self._exit()

    @staticmethod
    def _all_args(args: ast.arguments) -> list:
        out = list(getattr(args, "posonlyargs", []) or [])
        out += list(args.args) + list(args.kwonlyargs)
        if args.vararg:
            out.append(args.vararg)
        if args.kwarg:
            out.append(args.kwarg)
        return out

    def visit_ClassDef(self, node) -> None:
        for dec in node.decorator_list:
            self.visit(dec)
        for base in node.bases:
            self.visit(base)
        for kw in node.keywords:
            self.visit(kw.value)
        self._enter(node)
        for stmt in node.body:
            self.visit(stmt)
        self._exit()

    # ---------- 赋值：只访问右值与非 Name 目标 ----------

    def visit_Assign(self, node) -> None:
        self.visit(node.value)
        for t in node.targets:
            self._visit_target(t)

    def visit_AnnAssign(self, node) -> None:
        if node.value is not None:
            self.visit(node.value)
        self._consume_annotation(node.annotation)
        self._visit_target(node.target)

    def visit_AugAssign(self, node) -> None:
        self.visit(node.value)
        if isinstance(node.target, ast.Name):
            self._read(node.target.id, node.target)
        else:
            self._visit_target(node.target)

    def visit_NamedExpr(self, node) -> None:
        self.visit(node.value)

    def _visit_target(self, target) -> None:
        """赋值目标中只有 Attribute/Subscript 的基础对象是读引用。"""
        if isinstance(target, (ast.Attribute, ast.Subscript)):
            self.visit(target.value)
            if isinstance(target, ast.Subscript):
                self.visit(target.slice)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for el in target.elts:
                self._visit_target(el)
        elif isinstance(target, ast.Starred):
            self._visit_target(target.value)

    # ---------- import：不产生读引用 ----------

    def visit_Import(self, node) -> None:
        return

    def visit_ImportFrom(self, node) -> None:
        return

    # ---------- comprehension ----------

    def visit_ListComp(self, node) -> None:
        self._comprehension(node)

    def visit_SetComp(self, node) -> None:
        self._comprehension(node)

    def visit_DictComp(self, node) -> None:
        self._comprehension(node)

    def visit_GeneratorExp(self, node) -> None:
        self._comprehension(node)

    def _comprehension(self, node) -> None:
        if node.generators:
            self.visit(node.generators[0].iter)
        self._enter(node)
        for i, gen in enumerate(node.generators):
            if i > 0:
                self.visit(gen.iter)
            for cond in gen.ifs:
                self.visit(cond)
        if isinstance(node, ast.DictComp):
            self.visit(node.key)
            self.visit(node.value)
        else:
            self.visit(node.elt)
        self._exit()


def build_scope_table(tree: ast.Module) -> ScopeTable:
    """两阶段构建入口。"""
    from .scope_builder import ScopeBuilder

    table = ScopeTable()
    ScopeBuilder(table).build(tree)
    ReferenceResolver(table).run(tree)
    return table
