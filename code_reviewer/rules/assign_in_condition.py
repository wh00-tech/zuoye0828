"""assign-in-condition —— 条件判断中误用赋值运算符。error 级红线规则。

实现要点（补丁 v1.1）：
用**括号语义栈**而非整数深度。`(` 有两种语义：调用括号（内部 = 是合法
kwarg）与分组括号（内部 = 非法）。整数深度无法区分，会导致
`if (user_id = 100):` 漏报——已实测复现。

判据：`"call" not in stack` 时出现顶层 `=` 即命中。
不依赖 SyntaxError.msg 文本（该措辞随 CPython 版本变化）。
"""
from __future__ import annotations

import keyword
import tokenize
from tokenize import NAME, NEWLINE, OP

from ..engine.models import Channel, Issue
from ..engine.registry import register
from .base import Rule

# 词法噪声：剔除后状态机才能跨物理行连续扫描
TRIVIA = {tokenize.COMMENT, tokenize.NL, tokenize.INDENT, tokenize.DEDENT}
CONDITION_KEYWORDS = ("if", "while", "elif")
OPEN, CLOSE = "([{", ")]}"

MESSAGE = "条件判断中疑似误用赋值运算符 `=`，应为 `==`"
SUGGESTION = (
    "比较相等应使用 `==`；若确需在条件中赋值并使用其值，"
    "请改用海象运算符 `:=`"
)


@register
class AssignInConditionRule(Rule):
    """双通道规则：token 通道优先，退化到解析错误元数据。

    声明 RAW 是因为两条路径任一可用即可工作，run() 内部按实际
    可用通道选择路径。
    """

    name = "assign-in-condition"
    category = "语法严重错误"
    default_severity = "error"
    required_channels = Channel.RAW
    description = "条件判断中使用赋值运算符而非比较运算符"

    def run(self) -> list[Issue]:
        if Channel.TOKEN in self.ctx.channels and self.ctx.tokens:
            return self._scan_tokens()
        if Channel.ERRINFO in self.ctx.channels:
            return self._scan_error_line()
        return []

    # ---------- 主路径：token 语义栈 ----------

    def _scan_tokens(self) -> list[Issue]:
        issues: list[Issue] = []
        toks = [t for t in self.ctx.tokens if t.type not in TRIVIA]

        for idx, tok in enumerate(toks):
            if tok.type != NAME or tok.string not in CONDITION_KEYWORDS:
                continue
            if not self._is_statement_start(toks, idx):
                continue
            hit = self._scan_condition(toks, idx)
            if hit is not None:
                line, col = hit.start
                issues.append(self.report_at(
                    line, col + 1,
                    message=MESSAGE, suggestion=SUGGESTION,
                    end_line=hit.end[0], end_column=hit.end[1] + 1,
                    detector="token", confidence="high",
                ))
        return issues

    @staticmethod
    def _is_statement_start(toks: list, idx: int) -> bool:
        """排除三元表达式与推导式中的 if。

        `x = a if b else c` 与 `[i for i in r if i]` 里的 if 不是
        条件语句，其后没有冒号结构，不应参与扫描。
        判据：语句起始的 if/while/elif 前面是行首、NEWLINE 或冒号。
        """
        if idx == 0:
            return True
        prev = toks[idx - 1]
        if prev.type == NEWLINE:
            return True
        if prev.type == OP and prev.string in (":", ";"):
            return True
        # elif 总是语句起始
        return toks[idx].string == "elif"

    def _scan_condition(self, toks: list, start: int):
        """从条件关键字扫到条件末尾，返回非法 `=` 的 token 或 None。"""
        stack: list[str] = []
        prev = toks[start]
        has_lambda = False

        for tok in toks[start + 1:]:
            if tok.type == NEWLINE:
                break

            if tok.type == NAME and tok.string == "lambda":
                has_lambda = True

            if tok.type == OP:
                if tok.string in OPEN:
                    stack.append(self._classify_open(tok.string, prev))
                elif tok.string in CLOSE:
                    if stack:
                        stack.pop()
                elif tok.string == ":" and not stack:
                    break                      # 条件结束于顶层冒号
                elif tok.string == "=" and "call" not in stack:
                    if has_lambda:
                        # (lambda x=1: x) 的参数默认值
                        prev = tok
                        continue
                    return tok
                # ':=' 是独立 OP token，海象天然豁免
            prev = tok
        return None

    @staticmethod
    def _classify_open(bracket: str, prev) -> str:
        """按前一个有效 token 判定开括号语义。"""
        callable_end = (
            (prev.type == NAME and not keyword.iskeyword(prev.string))
            or (prev.type == OP and prev.string in ")]")
        )
        if bracket == "(":
            return "call" if callable_end else "group"
        if bracket == "[":
            return "sub" if callable_end else "group"
        return "group"

    # ---------- 兜底路径：解析错误所在行的单行词法 ----------

    def _scan_error_line(self) -> list[Issue]:
        """token 流不可用时，只对报错行做单行判断。

        用 tokenize 对该行单独词法化；失败则退回受限的字符扫描
        （仍不做整文件字符串匹配）。
        """
        err = self.ctx.parse_error
        if err is None:
            return []
        text = self.ctx.line_text(err.lineno)
        if not text:
            return []
        stripped = text.strip()
        if not any(stripped.startswith(k + " ") or stripped.startswith(k + "(")
                   for k in CONDITION_KEYWORDS):
            return []

        col = self._find_illegal_assign_in_line(text)
        if col is None:
            return []
        return [self.report_at(
            err.lineno, col + 1,
            message=MESSAGE, suggestion=SUGGESTION,
            detector="parse-error", confidence="medium",
        )]

    @staticmethod
    def _find_illegal_assign_in_line(text: str) -> int | None:
        """单行字符级语义栈，跳过字符串内容。"""
        stack: list[str] = []
        i = 0
        prev_char = ""
        n = len(text)
        while i < n:
            ch = text[i]
            if ch == "#":
                break
            if ch in "\"'":
                quote = ch
                i += 1
                while i < n and text[i] != quote:
                    i += 2 if text[i] == "\\" else 1
                i += 1
                prev_char = "s"
                continue
            if ch in OPEN:
                callable_end = prev_char.isalnum() or prev_char in "_)]"
                stack.append("call" if ch == "(" and callable_end else "group")
            elif ch in CLOSE:
                if stack:
                    stack.pop()
            elif ch == ":" and not stack:
                break
            elif ch == "=":
                nxt = text[i + 1] if i + 1 < n else ""
                if nxt == "=" or prev_char in "=!<>:+-*/%&|^":
                    i += 2 if nxt == "=" else 1
                    prev_char = "="
                    continue
                if "call" not in stack:
                    return i
            if not ch.isspace():
                prev_char = ch
            i += 1
        return None
