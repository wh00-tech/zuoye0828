"""scenario-rule —— 按场景加载的专属规则。warning 级。

单个 Visitor 挂载一组从配置动态实例化的 checker，单遍遍历 AST。
新增场景只需加 YAML 配置，不改 Python 代码。

test_case_10 验收：
  --scenario general  → 0 条
  --scenario grading  → 第 9 行 1 条 warning
"""
from __future__ import annotations

import ast
import logging

from ..engine.models import Issue
from ..engine.registry import get_checker, register
from .base import AstRule

log = logging.getLogger(__name__)


@register
class ScenarioRule(AstRule):
    """场景规则调度器。"""

    name = "scenario-rule"
    category = "特定场景"
    default_severity = "warning"
    description = "违反当前业务场景加载的专属规则"

    def run(self) -> list[Issue]:
        self.issues = []
        self.checkers = self._build_checkers()
        if not self.checkers:
            return []
        self.visit(self.ctx.tree)
        return self.issues

    def _build_checkers(self) -> list:
        """从配置的 checks 列表动态实例化 checker。"""
        out = []
        for spec in self.options.get("checks", []) or []:
            if not isinstance(spec, dict):
                continue
            if not spec.get("enabled", True):
                continue
            cid = spec.get("checker")
            cls = get_checker(cid)
            if cls is None:
                log.warning("场景 %s 引用了未注册的 checker: %s",
                            self.ctx.scenario, cid)
                continue
            out.append(cls(spec))
        return out

    # ---------- 挂载点 ----------

    def visit_FunctionDef(self, node) -> None:
        self._dispatch("check_function", node)
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node) -> None:
        self._dispatch("check_function", node)
        self.generic_visit(node)

    def visit_ClassDef(self, node) -> None:
        self._dispatch("check_class", node)
        self.generic_visit(node)

    def visit_Module(self, node) -> None:
        self._dispatch("check_module", node)
        self.generic_visit(node)

    def _dispatch(self, hook: str, node) -> None:
        """委托给各 checker，单个 checker 异常不影响其余。"""
        for checker in self.checkers:
            try:
                for issue in getattr(checker, hook)(node, self) or []:
                    self.add(issue)
            except Exception as exc:      # noqa: BLE001 - 逐 checker 隔离
                log.warning("场景 checker %s 执行失败: %s",
                            checker.checker_id, exc)
