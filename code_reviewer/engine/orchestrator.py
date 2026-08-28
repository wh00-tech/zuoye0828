"""编排层：声明式通道契约调度（补丁 3）。

调度器只做三件事：按契约筛选规则、逐规则隔离执行、聚合去重排序。
_dispatch 内不出现任何规则名或 parse_status 硬编码。
"""
from __future__ import annotations

import hashlib
import logging

from ..config.defaults import SUPPRESSION_ORDER
from ..config.loader import enabled_rules
from . import parser
from .models import Channel, Issue, ReviewContext, ToolError
from .registry import RULES
from .resolver import build_scope_table

log = logging.getLogger(__name__)


class FileReview:
    """单文件评审结果。"""

    def __init__(self, ctx: ReviewContext):
        self.ctx = ctx
        self.issues: list[Issue] = []
        self.tool_errors: list[ToolError] = []
        self.skipped_rules: list[dict] = []

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.ctx.source.encode("utf-8")).hexdigest()


def review_source(source: str, path: str, config: dict,
                  scenario: str = "general") -> FileReview:
    """评审一段源码，返回结构化结果。"""
    ctx = ReviewContext(path=path, source=source, scenario=scenario,
                        config=config)
    parser.parse(ctx)

    # AST 可用时构建作用域表，供 undefined/unused 规则共用
    if Channel.AST in ctx.channels:
        try:
            ctx.scope_table = build_scope_table(ctx.tree)
        except RecursionError as exc:
            log.warning(
                "%s 作用域分析递归超限（代码嵌套过深，通常是病态构造或生成代码）: %s",
                path, exc)
        except Exception as exc:      # noqa: BLE001
            log.warning("%s 作用域分析失败: %s", path, exc)

    review = FileReview(ctx)
    _dispatch(review, config)
    review.issues = _suppress(review.issues)
    review.issues = _dedup_sort(review.issues)
    return review


def _dispatch(review: FileReview, config: dict) -> None:
    """按声明式通道契约筛选并执行规则。"""
    ctx = review.ctx
    for name, spec in enabled_rules(config).items():
        cls = RULES.get(name)
        if cls is None:
            continue

        required = getattr(cls, "required_channels", Channel.RAW)
        if not ctx.channels.covers(required):
            review.skipped_rules.append({
                "rule": name,
                "reason": "channel_unavailable",
                "required": _channel_names(required),
                "available": _channel_names(ctx.channels),
            })
            log.debug("%s 跳过规则 %s：需要 %s，可用 %s",
                      ctx.path, name, required, ctx.channels)
            continue

        try:
            rule = cls(ctx, spec.get("options"), spec.get("severity"))
            produced = rule.run() or []
            review.issues.extend(produced)
        except RecursionError as exc:
            log.error(
                "规则 %s 执行时递归超限（代码嵌套过深，"
                "通常是病态构造或生成代码，如 500 层的 1+1+...+1）: %s",
                name, exc)
            review.tool_errors.append(ToolError(
                rule=name, error_type="RecursionError",
                message=f"代码嵌套过深导致递归超限: {exc}"))
        except Exception as exc:      # noqa: BLE001 - 单规则崩溃不中断整体
            log.error("规则 %s 执行异常: %s", name, exc, exc_info=True)
            review.tool_errors.append(ToolError(
                rule=name, error_type=type(exc).__name__, message=str(exc)
            ))


def _channel_names(ch: Channel) -> list[str]:
    return [c.name.lower() for c in Channel
            if c is not Channel.NONE and c in ch]


def _suppress(issues: list[Issue]) -> list[Issue]:
    """优先级压制：同一行命中多条语法类规则时只留最具体的。

    test_case_03 只出 assign-in-condition，不叠 syntax-error；
    test_case_08 只出 unbalanced-bracket。
    """
    present = {i.rule for i in issues}
    winner = next((r for r in SUPPRESSION_ORDER if r in present), None)
    if winner is None:
        return issues
    losers = set(SUPPRESSION_ORDER) - {winner}
    return [i for i in issues if i.rule not in losers]


def _dedup_sort(issues: list[Issue]) -> list[Issue]:
    seen: set[tuple] = set()
    out: list[Issue] = []
    for issue in issues:
        if issue.dedup_key in seen:
            continue
        seen.add(issue.dedup_key)
        out.append(issue)
    return sorted(out, key=lambda i: i.sort_key)


def review_file(path: str, config: dict, scenario: str = "general") -> FileReview:
    """读取并评审单个文件。编码与 IO 异常均降级为 tool_error。"""
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
        source = raw.decode("utf-8-sig")
    except FileNotFoundError:
        ctx = ReviewContext(path=path, source="", scenario=scenario,
                            config=config)
        review = FileReview(ctx)
        review.tool_errors.append(ToolError(
            rule="<io>", error_type="FileNotFoundError",
            message=f"文件不存在: {path}"))
        return review
    except UnicodeDecodeError as exc:
        ctx = ReviewContext(path=path, source="", scenario=scenario,
                            config=config)
        review = FileReview(ctx)
        review.tool_errors.append(ToolError(
            rule="<io>", error_type="UnicodeDecodeError",
            message=f"文件非 UTF-8 编码，跳过: {exc}"))
        return review
    except OSError as exc:
        ctx = ReviewContext(path=path, source="", scenario=scenario,
                            config=config)
        review = FileReview(ctx)
        review.tool_errors.append(ToolError(
            rule="<io>", error_type=type(exc).__name__, message=str(exc)))
        return review

    return review_source(source, path, config, scenario)
