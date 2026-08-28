"""ScopeBuilder：单遍构建作用域符号表并收集未定义引用。

关键设计：Python 的名字解析是"先收集整个作用域的绑定，再解析引用"
（函数体内可引用后面才定义的模块级函数）。故采用两阶段：
  阶段 1  预收集每个作用域的全部绑定（不判定引用）
  阶段 2  遍历引用点做解析判定
单遍 visitor 无法正确处理前向引用，会在正例上大量误报。
"""
from __future__ import annotations

import ast

from .annotations import names_in_annotation
from .scope import (COMPREHENSIONS, DYNAMIC_TRIGGERS, Scope, ScopeTable)


class ScopeBuilder(ast.NodeVisitor):
    """阶段 1：收集绑定，建立作用域树。"""

    def __init__(self, table: ScopeTable):
        self.table = table
        self.current: Scope | None = None

    def build(self, tree: ast.Module) -> ScopeTable:
        self.current = Scope(None, "module", tree)
        self.table.module = self.current
        self.table.all.append(self.current)
        for stmt in tree.body:
            self.visit(stmt)
        return self.table

    # ---------- 作用域进出 ----------

    def _push(self, kind: str, node) -> Scope:
        scope = Scope(self.current, kind, node)
        self.table.all.append(scope)
        self.current = scope
        return scope

    def _pop(self) -> None:
        self.current = self.current.parent

    # ---------- 函数 / 类 ----------

    def visit_FunctionDef(self, node) -> None:
        self._function(node)

    def visit_AsyncFunctionDef(self, node) -> None:
        self._function(node)

    def _function(self, node) -> None:
        # 函数名绑定在外层作用域
        self.current.bind(node.name, node.lineno, node.col_offset, "func", node)
        # 装饰器、默认值、注解在外层作用域求值
        for dec in node.decorator_list:
            self.visit(dec)
        for d in list(node.args.defaults) + [
            k for k in node.args.kw_defaults if k is not None
        ]:
            self.visit(d)

        scope = self._push("function", node)
        for arg in self._all_args(node.args):
            scope.bind(arg.arg, arg.lineno, arg.col_offset, "param", arg)
            scope.bindings[arg.arg].read = True   # 参数未使用不属本工具范围
        for stmt in node.body:
            self.visit(stmt)
        self._pop()

    def visit_Lambda(self, node) -> None:
        for d in list(node.args.defaults) + [
            k for k in node.args.kw_defaults if k is not None
        ]:
            self.visit(d)
        scope = self._push("function", node)
        for arg in self._all_args(node.args):
            scope.bind(arg.arg, arg.lineno, arg.col_offset, "param", arg)
            scope.bindings[arg.arg].read = True
        self.visit(node.body)
        self._pop()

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
        self.current.bind(node.name, node.lineno, node.col_offset, "class", node)
        for dec in node.decorator_list:
            self.visit(dec)
        for base in node.bases:
            self.visit(base)
        for kw in node.keywords:
            self.visit(kw.value)
        self._push("class", node)
        for stmt in node.body:
            self.visit(stmt)
        self._pop()

    # ---------- 绑定语句 ----------

    def visit_Assign(self, node) -> None:
        self.visit(node.value)
        for target in node.targets:
            self._bind_target(target)

    def visit_AnnAssign(self, node) -> None:
        if node.value is not None:
            self.visit(node.value)
        self._bind_target(node.target, has_value=node.value is not None)

    def visit_AugAssign(self, node) -> None:
        # x += 1 既读又写
        self.visit(node.value)
        self._bind_target(node.target, kind="assign")
        if isinstance(node.target, ast.Name):
            self.current.mark_read(node.target.id)

    def visit_NamedExpr(self, node) -> None:
        self.visit(node.value)
        self._bind_target(node.target)

    def _bind_target(self, target, kind="assign", has_value=True) -> None:
        """处理赋值目标，含元组/列表解包与星号。"""
        if isinstance(target, ast.Name):
            k = kind if has_value else "annotation-only"
            self.current.bind(target.id, target.lineno, target.col_offset, k,
                              target)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for el in target.elts:
                self._bind_target(el, kind="unpack", has_value=has_value)
        elif isinstance(target, ast.Starred):
            self._bind_target(target.value, kind="unpack", has_value=has_value)
        elif isinstance(target, (ast.Attribute, ast.Subscript)):
            # obj.attr = / d[k] = 不产生新名字，但要解析基础对象
            self.visit(target.value)

    def visit_Import(self, node) -> None:
        for alias in node.names:
            name = alias.asname or alias.name.split(".")[0]
            self.current.bind(name, node.lineno, node.col_offset, "import",
                              node)
            self.current.bindings[name].read = False

    def visit_ImportFrom(self, node) -> None:
        for alias in node.names:
            if alias.name == "*":
                self.current.unresolvable = True
                continue
            name = alias.asname or alias.name
            self.current.bind(name, node.lineno, node.col_offset, "import",
                              node)

    def visit_ExceptHandler(self, node) -> None:
        if node.type is not None:
            self.visit(node.type)
        if node.name:
            self.current.bind(node.name, node.lineno, node.col_offset,
                              "except", node)
            self.current.bindings[node.name].read = True
        for stmt in node.body:
            self.visit(stmt)

    def visit_With(self, node) -> None:
        self._with(node)

    def visit_AsyncWith(self, node) -> None:
        self._with(node)

    def _with(self, node) -> None:
        for item in node.items:
            self.visit(item.context_expr)
            if item.optional_vars is not None:
                self._bind_target(item.optional_vars, kind="with")
        for stmt in node.body:
            self.visit(stmt)

    def visit_For(self, node) -> None:
        self._for(node)

    def visit_AsyncFor(self, node) -> None:
        self._for(node)

    def _for(self, node) -> None:
        self.visit(node.iter)
        self._bind_target(node.target, kind="for")
        for stmt in node.body + node.orelse:
            self.visit(stmt)

    def visit_Global(self, node) -> None:
        self.current.declared_global.update(node.names)
        # 模块级也登记，供子作用域解析
        if self.table.module is not None:
            for n in node.names:
                self.table.module.declared_global.add(n)

    def visit_Nonlocal(self, node) -> None:
        self.current.declared_nonlocal.update(node.names)

    def visit_Match(self, node) -> None:
        self.visit(node.subject)
        for case in node.cases:
            self._bind_pattern(case.pattern)
            if case.guard is not None:
                self.visit(case.guard)
            for stmt in case.body:
                self.visit(stmt)

    def _bind_pattern(self, pattern) -> None:
        """match-case 的捕获模式产生绑定。"""
        for sub in ast.walk(pattern):
            if isinstance(sub, ast.MatchAs) and sub.name:
                self.current.bind(sub.name, sub.lineno, sub.col_offset,
                                  "for", sub)
            elif isinstance(sub, ast.MatchStar) and sub.name:
                self.current.bind(sub.name, sub.lineno, sub.col_offset,
                                  "unpack", sub)
            elif isinstance(sub, ast.MatchMapping) and sub.rest:
                self.current.bind(sub.rest, sub.lineno, sub.col_offset,
                                  "unpack", sub)

    # ---------- comprehension 独立作用域 ----------

    def visit_ListComp(self, node) -> None:
        self._comprehension(node)

    def visit_SetComp(self, node) -> None:
        self._comprehension(node)

    def visit_DictComp(self, node) -> None:
        self._comprehension(node)

    def visit_GeneratorExp(self, node) -> None:
        self._comprehension(node)

    def _comprehension(self, node) -> None:
        # 第一个 iter 在外层作用域求值
        if node.generators:
            self.visit(node.generators[0].iter)
        self._push("comprehension", node)
        for i, gen in enumerate(node.generators):
            self._bind_target(gen.target, kind="comp")
            if i > 0:
                self.visit(gen.iter)
            for cond in gen.ifs:
                self.visit(cond)
        if isinstance(node, ast.DictComp):
            self.visit(node.key)
            self.visit(node.value)
        else:
            self.visit(node.elt)
        self._pop()

    # ---------- 动态特性检测 ----------

    def visit_Call(self, node) -> None:
        func = node.func
        fname = (
            func.id if isinstance(func, ast.Name)
            else (func.attr if isinstance(func, ast.Attribute) else None)
        )
        if fname in DYNAMIC_TRIGGERS:
            self.current.unresolvable = True
        self.generic_visit(node)
