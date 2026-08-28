"""字符串类型注解解析（补丁 2）。

误报来源不是 `from __future__ import annotations`（实测该 future import
不改变 AST 形态，注解仍是 Subscript/Name 节点），而是**显式引号注解**：

    def g(d: "List[str]") -> "List[int]": ...

此时注解节点为 Constant，内部无任何 Name 节点，List 会被误报 unused-import。
最常见的形态是 TYPE_CHECKING 块内 import 配引号注解。

策略：用 ast.parse(mode="eval") 解析字符串内容提取符号，正则仅作降级。
"""
from __future__ import annotations

import ast
import re

_MAX_DEPTH = 3
# 保守的类型表达式形状：仅标识符、点、方括号、逗号、竖线、空白、引号
_TYPEISH = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\[\], |'\"]*$")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# 下标内的字符串是值而非类型引用，不应提取
_VALUE_SUBSCRIPTS = {"Literal", "Annotated"}


def names_in_annotation(node: ast.AST | None) -> set[str]:
    """提取注解节点引用的全部顶层符号名。

    同时处理三种形态：
      Name / Subscript      普通注解           List[str]
      Constant(str)         引号注解           "List[str]"
      嵌套 Constant(str)    部分引号注解       List["Bar"]
    """
    out: set[str] = set()
    if node is None:
        return out

    for sub in ast.walk(node):
        if isinstance(sub, ast.Name):
            out.add(sub.id)
        elif isinstance(sub, ast.Attribute):
            root = _attr_root(sub)
            if root is not None:
                out.add(root)
        elif isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            if not _inside_value_subscript(node, sub):
                out |= names_in_string(sub.value)
    return out


def names_in_string(text: str, depth: int = 0) -> set[str]:
    """解析字符串形式的类型注解，返回引用的符号名。"""
    out: set[str] = set()
    if depth > _MAX_DEPTH or not text or not text.strip():
        return out

    try:
        expr = ast.parse(text.strip(), mode="eval").body
    except (SyntaxError, ValueError):
        # 解析失败：仅当整体形似类型表达式时才用正则降级，
        # 避免把散文字符串里的单词当成符号引用
        if _TYPEISH.match(text.strip()):
            out.update(_IDENT.findall(text))
        return out

    for sub in ast.walk(expr):
        if isinstance(sub, ast.Name):
            out.add(sub.id)
        elif isinstance(sub, ast.Attribute):
            root = _attr_root(sub)
            if root is not None:
                out.add(root)
        elif isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            if not _inside_value_subscript(expr, sub):
                out |= names_in_string(sub.value, depth + 1)
    return out


def _attr_root(node: ast.Attribute) -> str | None:
    """取属性链根名：np.ndarray → np。"""
    cur: ast.AST = node
    while isinstance(cur, ast.Attribute):
        cur = cur.value
    return cur.id if isinstance(cur, ast.Name) else None


def _inside_value_subscript(root: ast.AST, target: ast.Constant) -> bool:
    """target 是否位于 Literal[...] / Annotated[...] 的下标内。"""
    for node in ast.walk(root):
        if not isinstance(node, ast.Subscript):
            continue
        base = node.value
        base_name = (
            base.id if isinstance(base, ast.Name)
            else (base.attr if isinstance(base, ast.Attribute) else None)
        )
        if base_name in _VALUE_SUBSCRIPTS:
            for sub in ast.walk(node.slice):
                if sub is target:
                    return True
    return False
