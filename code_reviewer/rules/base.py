"""规则基类与声明式通道契约（补丁 3）。

每条规则声明 required_channels，调度器按文件实际可用通道筛选，
不再硬编码"语法错误就跳过所有 AstRule"。
"""
from __future__ import annotations

import ast
from typing import Any

from ..engine.models import Channel, Issue, ReviewContext, Severity


class Rule:
    """规则基类。"""

    name: str = ""
    category: str = ""
    default_severity: str = "warning"
    required_channels: Channel = Channel.RAW
    description: str = ""

    def __init__(self, ctx: ReviewContext, options: dict[str, Any] | None = None,
                 severity: str | None = None):
        self.ctx = ctx
        self.options = options or {}
        self.severity = Severity.parse(severity or self.default_severity)

    def run(self) -> list[Issue]:
        raise NotImplementedError

    # ---------- 行号出口：全项目唯一的 Issue 构造入口 ----------

    def report_at(self, line: int, column: int | None = None, *,
                  message: str, suggestion: str,
                  end_line: int | None = None, end_column: int | None = None,
                  symbol: str | None = None, detector: str = "ast",
                  confidence: str = "high", sub_rule: str | None = None,
                  baseline_gap: bool = False,
                  severity: Severity | None = None) -> Issue:
        """按显式行列构造 Issue。列一律 1-based。"""
        return Issue(
            rule=self.name,
            category=self.category,
            severity=severity or self.severity,
            line=line,
            column=column,
            end_line=end_line,
            end_column=end_column,
            symbol=symbol,
            message=message,
            suggestion=suggestion,
            snippet=self.ctx.line_text(line),
            detector=detector,
            confidence=confidence,
            sub_rule=sub_rule,
            baseline_gap=baseline_gap,
        )

    def report_node(self, node: ast.AST, *, message: str, suggestion: str,
                    symbol: str | None = None, **kw) -> Issue:
        """按 AST 节点构造 Issue，自动完成列基准归一（0→1）。

        AST 的 col_offset 是 0-based，token 与人类阅读习惯是 1-based，
        统一在此处 +1，规则实现内不做行列算术。
        """
        return self.report_at(
            line=node.lineno,
            column=getattr(node, "col_offset", 0) + 1,
            end_line=getattr(node, "end_lineno", None),
            end_column=(getattr(node, "end_col_offset", None) + 1
                        if getattr(node, "end_col_offset", None) is not None
                        else None),
            message=message, suggestion=suggestion, symbol=symbol, **kw
        )


class AstRule(Rule, ast.NodeVisitor):
    """基于 AST Visitor 的规则。

    子类实现 visit_XXX 方法；run() 负责遍历并汇总。
    要求 AST 通道可用。
    """

    required_channels = Channel.AST

    def __init__(self, ctx, options=None, severity=None):
        Rule.__init__(self, ctx, options, severity)
        self.issues: list[Issue] = []

    def run(self) -> list[Issue]:
        self.issues = []
        self.visit(self.ctx.tree)
        return self.issues

    def add(self, issue: Issue) -> None:
        self.issues.append(issue)


class TokenRule(Rule):
    """基于 token 流的规则。要求 TOKEN 通道可用。

    用于 AST 不可用但词法成功的场景（如条件中误用赋值——该缺陷
    本身导致 ast.parse 失败，只能在 token 层检测）。
    """

    required_channels = Channel.TOKEN


class ParseFailureRule(Rule):
    """基于解析错误元数据的规则。要求 ERRINFO 通道可用。

    用于 AST 与词法均失败的场景（如 f-string 缺闭合花括号）。
    """

    required_channels = Channel.ERRINFO


class ScenarioChecker:
    """场景子规则。由 ScenarioRule 单遍遍历时委托调用。"""

    checker_id: str = ""

    def __init__(self, config: dict[str, Any]):
        self.config = config or {}

    def check_function(self, node, rule) -> list[Issue]:
        return []

    def check_class(self, node, rule) -> list[Issue]:
        return []

    def check_module(self, node, rule) -> list[Issue]:
        return []
