"""字符级括号配对状态机。

用于 tokenize 也失败的场景（如 test_case_08 的 f-string 缺闭合），
此时没有 token 流可用，只能扫字符。必须正确跳过字符串、注释、转义，
否则 `if d["k=v"]:` 这类代码会误报。
"""
from __future__ import annotations

from dataclasses import dataclass

PAIRS = {")": "(", "]": "[", "}": "{"}
CLOSE_OF = {"(": ")", "[": "]", "{": "}"}


@dataclass(frozen=True)
class BracketDefect:
    """括号缺陷。line/column 为 1-based，锚在开括号处。"""

    line: int
    column: int
    bracket: str      # 未闭合的开括号
    expect: str       # 期望的闭合符
    kind: str         # unclosed / unexpected_close / mismatch


def find_bracket_defect(source: str) -> BracketDefect | None:
    """返回首个括号缺陷，无缺陷返回 None。

    状态机跳过：单/双引号字符串（含三引号）、行注释、反斜杠转义。
    f-string 的 `{}` 不计入配对——f-string 内的花括号由 CPython 词法
    单独诊断（见 parser 的 fstring_brace 分支），这里只管代码结构括号。
    """
    stack: list[tuple[str, int, int]] = []
    line = 1
    col = 0
    i = 0
    n = len(source)

    while i < n:
        ch = source[i]
        col += 1

        if ch == "\n":
            line += 1
            col = 0
            i += 1
            continue

        # 行注释：跳到行尾
        if ch == "#":
            while i < n and source[i] != "\n":
                i += 1
            continue

        # 字符串：识别前缀（r/b/f/u 及组合）与三引号
        if ch in "\"'":
            quote, size = _quote_at(source, i)
            i, line, col = _skip_string(source, i, quote, size, line, col)
            continue

        if ch in "([{":
            stack.append((ch, line, col))
        elif ch in ")]}":
            want = PAIRS[ch]
            if not stack:
                return BracketDefect(line, col, ch, want, "unexpected_close")
            open_ch, oline, ocol = stack.pop()
            if open_ch != want:
                # 交叉不匹配，如 (] —— 锚在开括号
                return BracketDefect(
                    oline, ocol, open_ch, CLOSE_OF[open_ch], "mismatch"
                )

        i += 1

    if stack:
        open_ch, oline, ocol = stack[0]
        return BracketDefect(oline, ocol, open_ch, CLOSE_OF[open_ch], "unclosed")
    return None


def _quote_at(source: str, i: int) -> tuple[str, int]:
    """返回 (引号字符, 引号长度)。三引号长度为 3。"""
    ch = source[i]
    if source[i:i + 3] in ('"""', "'''"):
        return ch, 3
    return ch, 1


def _skip_string(
    source: str, i: int, quote: str, size: int, line: int, col: int
) -> tuple[int, int, int]:
    """从开引号跳到闭引号之后，返回新的 (i, line, col)。

    未闭合的字符串会一直扫到文件末尾——这不属于括号缺陷，
    交给 CPython 的 SyntaxError 诊断，此处只需保证不把字符串内容
    当作代码解析。
    """
    end_marker = quote * size
    i += size
    col += size

    while i < len(source):
        ch = source[i]
        if ch == "\\":
            # 转义：跳过两个字符（含 \" \' \\ \n）
            if i + 1 < len(source) and source[i + 1] == "\n":
                line += 1
                col = 0
                i += 2
                continue
            i += 2
            col += 2
            continue
        if ch == "\n":
            line += 1
            col = 0
            i += 1
            continue
        if source.startswith(end_marker, i):
            i += size
            col += size
            return i, line, col
        i += 1
        col += 1

    return i, line, col
