"""三通道解析层。

通道 A  ast.parse    → AST 可用
通道 B  tokenize     → token 流可用
通道 C  异常元数据    → 结构化错误信息 + 字符级括号栈

实测依据（Python 3.14.6）：
  test_case_03  ast 失败 / tokenize 成功        → TOKEN|RAW|ERRINFO
  test_case_08  ast 失败 / tokenize 也失败      → RAW|ERRINFO
纯 AST 单通道会在这两个 error 红线用例上 100% 漏报，故必须三通道。
"""
from __future__ import annotations

import ast
import io
import logging
import tokenize

from .models import Channel, ParseErrorInfo, ReviewContext

log = logging.getLogger(__name__)

# f-string 花括号缺失的结构特征：CPython 各版本 msg 措辞不同，
# 但都包含 f-string 与花括号两个要素，故用要素组合而非整句匹配。
_FSTRING_HINTS = ("f-string", "fstring", "f'", 'f"')
_BRACE_HINTS = ("'}'", "}", "expecting")


def parse(ctx: ReviewContext) -> ReviewContext:
    """填充 ctx 的 tree / tokens / parse_error / channels。"""
    ctx.lines = ctx.source.splitlines()
    ctx.channels = Channel.RAW

    _try_ast(ctx)
    _try_tokenize(ctx)

    if ctx.parse_error is not None:
        ctx.channels |= Channel.ERRINFO

    log.debug("%s 可用通道: %s", ctx.path, ctx.channels)
    return ctx


def _try_ast(ctx: ReviewContext) -> None:
    """通道 A。"""
    try:
        ctx.tree = ast.parse(ctx.source, filename=ctx.path)
        ctx.channels |= Channel.AST
    except SyntaxError as exc:
        ctx.parse_error = _normalize(exc)
        log.info(
            "%s AST 解析失败(%s) 第 %s 行: %s",
            ctx.path, ctx.parse_error.kind,
            ctx.parse_error.lineno, ctx.parse_error.raw_msg,
        )
    except (ValueError, RecursionError, MemoryError) as exc:
        # 空字节、超深嵌套等非 SyntaxError 的解析失败
        ctx.parse_error = ParseErrorInfo(
            kind="generic", lineno=1, offset=1,
            raw_msg=str(exc), exc_type=type(exc).__name__,
        )


def _try_tokenize(ctx: ReviewContext) -> None:
    """通道 B。独立于通道 A：AST 失败时词法可能仍成功（test_case_03）。"""
    try:
        ctx.tokens = list(
            tokenize.generate_tokens(io.StringIO(ctx.source).readline)
        )
        ctx.channels |= Channel.TOKEN
    except (tokenize.TokenError, IndentationError, SyntaxError) as exc:
        ctx.tokens = []
        if ctx.parse_error is None:
            ctx.parse_error = _normalize(exc)
        log.info("%s 词法分析失败: %s", ctx.path, exc)


def _normalize(exc: BaseException) -> ParseErrorInfo:
    """把各类解析异常归一为 ParseErrorInfo。

    kind 判定顺序：indent → fstring_brace → bracket → generic。
    只用异常类型与结构要素，不依赖 msg 整句文本。
    """
    if isinstance(exc, tokenize.TokenError):
        msg = str(exc.args[0]) if exc.args else "词法错误"
        lineno, offset = 1, 1
        if len(exc.args) > 1 and isinstance(exc.args[1], tuple):
            pos = exc.args[1]
            lineno = int(pos[0]) if len(pos) > 0 else 1
            offset = int(pos[1]) if len(pos) > 1 else 1
        return ParseErrorInfo(
            kind=_classify(msg, type(exc).__name__),
            lineno=max(1, lineno), offset=max(1, offset),
            raw_msg=msg, exc_type="TokenError",
        )

    msg = getattr(exc, "msg", None) or str(exc)
    return ParseErrorInfo(
        kind=_classify(msg, type(exc).__name__),
        lineno=max(1, int(getattr(exc, "lineno", None) or 1)),
        offset=max(1, int(getattr(exc, "offset", None) or 1)),
        raw_msg=str(msg),
        text=getattr(exc, "text", None),
        exc_type=type(exc).__name__,
    )


def _classify(msg: str, exc_type: str) -> str:
    """结构特征分类。"""
    if exc_type in ("IndentationError", "TabError"):
        return "indent"
    low = msg.lower()
    if any(h in low for h in _FSTRING_HINTS) and any(
        h in low for h in _BRACE_HINTS
    ):
        return "fstring_brace"
    if "unexpected indent" in low or "indent" in low:
        return "indent"
    if any(k in low for k in ("closing paren", "was never closed",
                              "unmatched", "invalid syntax")):
        return "bracket" if "paren" in low or "closed" in low or "unmatched" in low else "generic"
    return "generic"
