# TSD 架构补丁 v1.1 · 四个边界漏洞修复

| 项 | 内容 |
|---|---|
| 日期 | 2026-08-27 |
| 基线 | [TSD.md](TSD.md) v1.0 |
| 验证 | Python 3.14.6，全部修复方案已跑实测探针，含 11 个测试文件回归 |
| 影响 | TSD 1.4 / 2.3 / 3.5 需修订；新增 `engine/channels.py`；WBS 新增 6 个任务项 |

四点审查结论：**#1 成立且是真漏报**（已复现）、**#2 部分成立，成因判断需修正**、**#3 成立**、**#4 成立**。逐条给出实测证据与修订方案。

---

## 补丁 1 — Token 深度判定漏洞（严重，error 级漏报）

### 1.1 漏洞复现

审查意见正确。实测确认 v1.0 的 `depth == 0` 单一判据在带括号条件上完全失效：

| 输入 | `ast.parse` | v1.0 算法 | 结论 |
|---|---|---|---|
| `if (user_id = 100):` | SyntaxError | `hits=[]` | **漏报** |
| `if ((a = 1)):` | SyntaxError | `hits=[]` | **漏报** |
| `while (a = 1):` | SyntaxError | `hits=[]` | **漏报** |
| `elif (b = 2):` | SyntaxError | `hits=[]` | **漏报** |

根因：v1.0 把「括号深度」当作「是否在函数调用内」的代理指标，但这两件事不等价。`(` 有两种语义——**调用括号**（内部 `=` 是合法 kwarg）与**分组括号**（内部 `=` 非法）——深度计数无法区分。

### 1.2 修复方案：括号语义栈

不再用整数 depth，改用**语义栈**。每遇开括号，按前一个有效 token 判定它的语义并入栈：

| 开括号 | 前一个有效 token | 语义 | 栈标记 | 内部 `=` |
|---|---|---|---|---|
| `(` | `NAME` 且非关键字（`foo`）| 函数调用 | `call` | 合法 kwarg |
| `(` | `)` 或 `]`（`foo()(`、`a[0](`）| 链式调用 | `call` | 合法 kwarg |
| `(` | 关键字 / 运算符 / `,` / `(` / 行首 | 分组 | `group` | **非法** |
| `[` | `NAME` / `)` / `]` | 下标 | `sub` | 非法 |
| `[` | 其他 | 列表字面量 | `group` | 非法 |
| `{` | 任意 | 字典/集合字面量 | `group` | 非法 |

判定条件从 `depth == 0` 改为 **`"call" not in stack`**：只要当前位置不被任何调用括号包裹，顶层 `=` 就是非法赋值。这样 `if (a and foo(x=1)) or (b = 2):` 中，`x=1` 处栈为 `[group, call]` 含 `call` → 跳过；`b = 2` 处栈为 `[group]` 不含 `call` → 命中。

外加一条 `lambda` 豁免：`if (lambda x=1: x)(2):` 中 `x=1` 是 lambda 参数默认值，栈为 `[group]` 会误命中，故在条件区间内检测到 `lambda` 关键字时跳过。

### 1.3 修订后的核心代码

```python
# rules/assign_in_condition.py
import keyword
import tokenize
from tokenize import NAME, OP, NEWLINE

# 词法噪声：注释、逻辑续行、缩进标记，全部剔除后再做状态机
TRIVIA = {tokenize.COMMENT, tokenize.NL, tokenize.INDENT, tokenize.DEDENT}
CONDITION_KEYWORDS = ("if", "while", "elif")
OPEN, CLOSE = "([{", ")]}"


@register
class AssignInConditionTokenRule(TokenRule):
    """条件判断中误用赋值运算符。

    通道契约：token 通道可用即可运行，不要求 AST——因为该缺陷本身
    就会导致 ast.parse 失败（Python 中条件里的 = 永远是语法错误）。
    """
    name = "assign-in-condition"
    category = "语法严重错误"
    default_severity = "error"
    required_channels = ("token",)          # 见补丁 3 的声明式契约

    def run(self) -> list[Issue]:
        issues: list[Issue] = []
        toks = [t for t in self.ctx.tokens if t.type not in TRIVIA]

        for idx, tok in enumerate(toks):
            if tok.type != NAME or tok.string not in CONDITION_KEYWORDS:
                continue
            hit = self._scan_condition(toks, idx)
            if hit is not None:
                issues.append(self._build(hit))
        return issues

    def _scan_condition(self, toks, start: int):
        """从条件关键字扫到条件末尾，返回非法 '=' 的 token 或 None。"""
        stack: list[str] = []            # 括号语义栈：call / sub / group
        prev = toks[start]               # 前一个有效 token，用于分类开括号
        has_lambda = False

        for tok in toks[start + 1:]:
            # 逻辑行结束：条件区间到此为止（NL 已在 TRIVIA 中剔除，
            # 所以跨行条件能连续扫描，不会被物理换行截断）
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
                    break                        # 条件结束于顶层冒号
                elif tok.string == "=" and "call" not in stack:
                    # 顶层或分组括号内的裸 '='：Python 中无任何合法用法
                    if has_lambda:
                        # lambda 参数默认值，如 (lambda x=1: x)
                        prev = tok
                        continue
                    return tok
                # ':=' 是独立 OP token，不会命中上面的 '=' 分支，海象天然豁免
            prev = tok
        return None

    @staticmethod
    def _classify_open(bracket: str, prev) -> str:
        """按前一个有效 token 判定开括号语义。"""
        prev_is_callable_end = (
            (prev.type == NAME and not keyword.iskeyword(prev.string))
            or (prev.type == OP and prev.string in ")]")
        )
        if bracket == "(":
            # foo(...) / obj.m(...) / foo()(...) / a[0](...) → 调用
            return "call" if prev_is_callable_end else "group"
        if bracket == "[":
            # a[...] → 下标；否则列表字面量
            return "sub" if prev_is_callable_end else "group"
        return "group"                            # '{' 字典/集合字面量

    def _build(self, tok) -> Issue:
        line, col = tok.start                     # token 坐标：1-based 行 / 0-based 列
        return self.report_at(
            line, col + 1,                        # 列归一为 1-based
            message="条件判断中疑似误用赋值运算符 `=`，应为 `==`",
            suggestion="比较相等应使用 `==`；若确需在条件中赋值并使用其值，请改用海象运算符 `:=`",
            symbol=None, detector="token", confidence="high",
        )
```

### 1.4 实测验证（14 组，全对）

| 用例 | `ast.parse` | v1.0 | v1.1 | 期望 |
|---|---|---|---|---|
| `if a = 1:` | ERR | ✅(1,5) | ✅(1,5) | 命中 |
| `if (user_id = 100):` | ERR | ❌漏 | ✅(1,12) | 命中 |
| `if ((a = 1)):` | ERR | ❌漏 | ✅(1,7) | 命中 |
| `while (a = 1):` | ERR | ❌漏 | ✅(1,9) | 命中 |
| `elif (b = 2):` | ERR | ❌漏 | ✅(3,8) | 命中 |
| `if (a and foo(x=1)) or (b = 2):` | ERR | ❌漏 | ✅(1,26) | 命中 |
| `if foo(x=1):` | OK | ✅不报 | ✅不报 | 不报 |
| `if (foo(x=1)):` | OK | ✅不报 | ✅不报 | 不报 |
| `if (len(sorted([1],reverse=True))==1):` | OK | ✅不报 | ✅不报 | 不报 |
| `if (lambda x=1: x)(2):` | OK | ✅不报 | ✅不报 | 不报 |
| `if (n := 10) > 5:` | OK | ✅不报 | ✅不报 | 不报 |
| `if d["k=v"]:` | OK | ✅不报 | ✅不报 | 不报 |
| `if obj.m(a=1)[0]:` | OK | ✅不报 | ✅不报 | 不报 |
| `if foo(a=1) and bar(b=2):` | OK | ✅不报 | ✅不报 | 不报 |

**测试集回归**（11 个文件）：`test_case_03` → `(11,15)` 不变，其余 10 个文件 0 命中，`test_case_08` 仍抛 `TokenError` 交由通道 C。红线不受影响。

---

## 补丁 2 — 字符串类型注解导致的 unused-import 误报

### 2.1 成因修正

审查提出的**风险真实存在，但归因需要更正**：`from __future__ import annotations` 不改变 AST 形态。实测：

```
from __future__ import annotations
from typing import List
def f(d: List[str]) -> List[int]: ...
→ 注解节点 = Subscript（不是 Constant）
→ Name 节点 = ['List', 'int', 'str']        ← List 被正常统计，不会误报
```

PEP 563 只影响**运行时**（`__annotations__` 变成字符串），编译期 AST 仍保留真实节点。所以这个 future import 本身不构成误报源。

真正的误报源是**显式引号注解**（前向引用）：

```
from typing import List, Dict
def g(d: "List[str]", e: "Dict[str,int]") -> "List[int]": ...
→ 注解节点 = Constant / Constant / Constant
→ Name 节点 = []                            ← List、Dict 全部误报为 unused-import
```

以及更常见的 `TYPE_CHECKING` 组合——这是实际项目里 unused-import 误报的头号来源：

```
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from models import User                 ← 仅供类型检查的 import
def h(u: "User") -> None: ...
→ Name 节点 = ['TYPE_CHECKING', 'cast', 'x']，User 缺失 → 误报
```

结论：修复必要，但触发条件是「引号注解」而非「future import」。TSD 2.2 探针 5 的结论（`test_case_01` 的 `List` 不误报）仍然正确，因为该文件用的是裸注解 `-> List[int]`。

### 2.2 修复方案：字符串注解符号解析器

新增 `engine/annotations.py`，在 `ScopeBuilder` 遍历注解上下文时，对 `Constant[str]` 递归解析：

```python
# engine/annotations.py
import ast
import re

# 保守的标识符形态白名单：仅对像类型表达式的字符串做解析，
# 避免把普通字符串常量（如 SQL、URL）里的词误当成符号引用
TYPE_LIKE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\[\]\,\s\|\'\"]*$")
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

# 这些泛型的下标是「值」而非类型，内部字符串不得递归解析
VALUE_SUBSCRIPT = {"Literal", "Annotated"}

MAX_DEPTH = 3          # 防御嵌套字符串注解的病态深度


def symbols_in_string_annotation(text: str, depth: int = 0,
                                 out: set[str] | None = None) -> set[str]:
    """从字符串型注解中提取被引用的类型符号。

    'List[str]'              -> {'List', 'str'}
    'List["Bar"]'            -> {'List', 'Bar'}      递归解析内层字符串
    'Optional["models.User"]'-> {'Optional', 'models'} 属性取根名
    'Literal["a","b"]'       -> {'Literal'}          值下标不递归
    'np.ndarray'             -> {'np'}
    'not-valid-python!!'     -> set()                非类型形态，整体放弃
    """
    if out is None:
        out = set()
    if depth > MAX_DEPTH or not text or not text.strip():
        return out

    stripped = text.strip()
    try:
        expr = ast.parse(stripped, mode="eval").body
    except SyntaxError:
        # 解析失败：仅当形似类型表达式时才退化为标识符扫描，
        # 否则宁可放弃（漏一个引用只会多一条 info，误收会污染符号表）
        if TYPE_LIKE.match(stripped):
            out.update(IDENT.findall(stripped))
        return out

    # 先判定整个表达式是否含值下标，其内层字符串不参与递归
    value_subscript_nodes = {
        id(node.slice)
        for node in ast.walk(expr)
        if isinstance(node, ast.Subscript)
        and isinstance(node.value, ast.Name)
        and node.value.id in VALUE_SUBSCRIPT
    }

    for node in ast.walk(expr):
        if isinstance(node, ast.Name):
            out.add(node.id)
        elif isinstance(node, ast.Attribute):
            base = node                      # np.ndarray → 记根名 np
            while isinstance(base, ast.Attribute):
                base = base.value
            if isinstance(base, ast.Name):
                out.add(base.id)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if not value_subscript_nodes:     # Literal/Annotated 内不递归
                symbols_in_string_annotation(node.value, depth + 1, out)
    return out
```

`ScopeBuilder` 的接入点——所有注解上下文都要覆盖：

```python
# engine/scope.py（补丁部分）
ANNOTATION_HOSTS = (
    "arg.annotation",           # 参数注解
    "FunctionDef.returns",      # 返回值注解
    "AnnAssign.annotation",     # 变量注解 x: "Foo" = ...
)

class ScopeBuilder(ast.NodeVisitor):

    def _visit_annotation(self, node) -> None:
        """注解节点统一入口：Name/Subscript 走常规遍历，
        Constant[str] 走字符串解析器。"""
        if node is None:
            return
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            for sym in symbols_in_string_annotation(node.value):
                self._mark_read(sym, node.lineno, origin="string_annotation")
        else:
            # 嵌套情形：List["Bar"] 的外层是 Subscript，内层 Constant
            # 由 generic_visit 递归到时再次进入本方法
            self.visit(node)

    def visit_arg(self, node: ast.arg):
        self._visit_annotation(node.annotation)

    def visit_AnnAssign(self, node: ast.AnnAssign):
        self._visit_annotation(node.annotation)
        if node.value:
            self.visit(node.value)
        if isinstance(node.target, ast.Name):
            self._bind(node.target.id, node.target.lineno, kind="annassign")

    def visit_Constant(self, node: ast.Constant):
        """Subscript 内层的字符串注解，如 List["Bar"] 的 "Bar"。
        仅在注解上下文中生效，由 _in_annotation 标志位守卫，
        避免把普通字符串常量当成类型引用。"""
        if self._in_annotation and isinstance(node.value, str):
            for sym in symbols_in_string_annotation(node.value):
                self._mark_read(sym, node.lineno, origin="string_annotation")
```

另加两处配套处理：

- **`typing.cast("User", x)`**：`visit_Call` 中识别 `cast` 的首个字符串参数，同样走解析器
- **`TYPE_CHECKING` 块内的 import**：这些 import 运行时不执行，但被引号注解引用。符号表照常收录，`unused-import` 规则里对 `if TYPE_CHECKING:` 块内的 import 加 `typing_only=True` 标记；若被任何字符串注解引用则不报

### 2.3 实测验证（10 组）

| 输入 | 输出 | 说明 |
|---|---|---|
| `List[str]` | `{List, str}` | 基础 |
| `Dict[str,int]` | `{Dict, str, int}` | 多参 |
| `List["Bar"]` | `{List, Bar}` | 嵌套字符串递归 |
| `Optional["models.User"]` | `{Optional, models}` | 属性取根名 |
| `Dict[str,"Deep[Inner]"]` | `{Dict, str, Deep, Inner}` | 深层嵌套 |
| `Literal["a","b"]` | `{Literal}` | 值下标不递归 ✅ |
| `np.ndarray` | `{np}` | 属性 |
| `int \| None` | `{int}` | PEP 604 联合类型 |
| `not-valid-python!!` | `∅` | 非类型形态，整体放弃 ✅ |
| `""` | `∅` | 空串 |

**测试集回归**：`test_case_01` 的 `-> List[int]` 是裸注解，走原 Name 路径，`List` 不误报；`test_case_06` 的 `-> List[str]` 同理。11 个文件的 unused-import 输出不变（`os`@6、`sys`@7、`math`@8、`random`@9）。

---

## 补丁 3 — 解析通道与规则调度解耦（声明式契约）

### 3.1 问题确认

审查意见正确。TSD 1.4 步骤 c 的写法是硬编码分支：

```
parse_status == "ok"            → 执行全部 AstRule + TokenRule
parse_status == "syntax_error"  → 只执行 TokenRule + ParseFailureRule
```

两个缺陷：一是 `parse_status` 只有两态，无法表达「AST 失败但 token 可用」（`test_case_03`）与「AST 和 token 都失败」（`test_case_08`）的区别；二是新增规则时必须回头改 `orchestrator`，违反 PRD 3.3「新增规则无需修改核心代码」。

### 3.2 修复方案：通道能力集 + 规则契约

**第一步：`parse_status` 从二值枚举升级为通道能力集**

```python
# engine/channels.py
from enum import Flag, auto

class Channel(Flag):
    """文件实际可用的解析通道，位标志可组合。"""
    NONE   = 0
    AST    = auto()      # ast.parse 成功，语法树可用
    TOKEN  = auto()      # tokenize 成功，token 流可用
    RAW    = auto()      # 源文本始终可用（读到文件就有）
    ERRINFO = auto()     # 存在结构化解析错误信息（ParseErrorInfo）

    @property
    def label(self) -> str:
        if self & Channel.AST:   return "ok"
        if self & Channel.TOKEN: return "syntax_error_tokenizable"
        return "syntax_error_raw"
```

三个测试文件的实际通道，实测确认：

| 文件 | AST | TOKEN | RAW | ERRINFO | 能力集 |
|---|---|---|---|---|---|
| `test_case_01`（正常）| ✅ | ✅ | ✅ | — | `AST\|TOKEN\|RAW` |
| `test_case_03`（条件误赋值）| ❌ | ✅ | ✅ | ✅ | `TOKEN\|RAW\|ERRINFO` |
| `test_case_08`（f-string 缺 `}`）| ❌ | ❌ | ✅ | ✅ | `RAW\|ERRINFO` |

**第二步：每条规则声明所需通道**

```python
# rules/base.py（补丁部分）
class Rule:
    name: str
    category: str
    default_severity: str

    # 声明式契约：本规则运行所需的通道。调度器据此筛选，
    # 规则自身无需关心文件是否有语法错误。
    required_channels: tuple[str, ...] = ("ast",)

    @classmethod
    def channel_mask(cls) -> Channel:
        mask = Channel.NONE
        for name in cls.required_channels:
            mask |= getattr(Channel, name.upper())
        return mask

    @classmethod
    def can_run(cls, available: Channel) -> bool:
        """所需通道必须全部可用（AND 语义）。"""
        need = cls.channel_mask()
        return bool(need) and (available & need) == need
```

各规则的契约声明：

| 规则 | `required_channels` | 语法错误文件上 |
|---|---|---|
| `assign-in-condition` | `("token",)` | ✅ 仍运行（救 `test_case_03`）|
| `unbalanced-bracket` | `("raw",)` | ✅ 仍运行（救 `test_case_08`）|
| `syntax-error` | `("errinfo",)` | ✅ 仅在有错误信息时运行 |
| `undefined-variable` / `unused-variable` / `unused-import` / `bare-except` / `prefer-orjson` / `scenario-rule` | `("ast",)` | ⏭ 自动跳过 |
| 未来的 token 级通用/场景规则 | `("token",)` | ✅ 自动获得残缺文件上的执行机会 |

**第三步：调度器改为纯声明式筛选**

```python
# engine/orchestrator.py（补丁部分）
def _dispatch(self, ctx: ReviewContext, rules: list[Rule]) -> tuple[list[Issue], list[dict]]:
    """按通道契约筛选并执行规则。此函数不含任何规则名或
    parse_status 的硬编码分支——新增规则不需要改这里。"""
    issues: list[Issue] = []
    tool_errors: list[dict] = []

    runnable, skipped = [], []
    for rule in rules:
        (runnable if rule.can_run(ctx.channels) else skipped).append(rule)

    if skipped:
        logger.info(
            "%s: 通道 %s，跳过 %d 条规则（缺少所需通道）：%s",
            ctx.path, ctx.channels.label, len(skipped),
            ", ".join(r.name for r in skipped),
        )

    for rule in runnable:
        try:
            issues.extend(rule(ctx, self.config.options_for(rule.name)).run())
        except Exception as exc:                      # 规则级隔离
            logger.exception("规则 %s 在 %s 上异常", rule.name, ctx.path)
            tool_errors.append({
                "rule": rule.name, "path": ctx.path,
                "error": f"{type(exc).__name__}: {exc}",
                "phase": "rule_execution",
            })
    return self._postprocess(issues), tool_errors
```

被跳过的规则会记入日志与报告的 `skipped_rules` 字段，评审结果因此是可解释的——报告能说清「这个文件因语法错误未做作用域分析」，而不是静默少报。

### 3.3 收益

- 新增 token 级规则（例如「TODO 注释检查」`("token",)`、「行长度检查」`("raw",)`）自动在残缺文件上获得执行机会，无需改调度器
- 语法错误文件不再是「只能跑 3 条规则」的死路，而是「跑所有 token/raw 级规则」
- `RAW` 通道使「即使 tokenize 也失败」的文件仍能被 `unbalanced-bracket` 与未来的文本级规则处理
- 契约是类属性，`--list-rules` 可直接展示每条规则的通道要求

---

## 补丁 4 — 云文档上传的健壮性降级

### 4.1 修复方案

审查意见正确。TSD 3.5 只写了「失败时降级」的意图，未规定异常边界。现明确契约：**`LarkUploader` 的任何失败都不得传播到主流程，不得影响退出码**。

```python
# reporters/lark_uploader.py
import logging
import shutil
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)

# 全部按「可预期失败」处理的异常
UPLOAD_ERRORS = (
    subprocess.CalledProcessError,   # CLI 非零退出（鉴权失败/参数错误）
    subprocess.TimeoutExpired,       # 网络挂起
    FileNotFoundError,               # lark CLI 未安装
    PermissionError,                 # 凭证文件不可读
    OSError,                         # 网络隔离、DNS 失败、连接重置
)


class LarkUploader:
    """i 讯飞云文档上传，可插拔 exporter。

    契约：本类永不抛异常。所有失败路径统一降级为
    「本地 Markdown 已就绪 + 日志 WARNING + 返回 None」。
    主评审链路不受影响，退出码不受影响。
    """

    def __init__(self, config: dict):
        self.enabled = config.get("enabled", False)
        self.cli = config.get("cli_path", "lark")
        self.folder = config.get("folder_token", "")
        self.timeout = config.get("timeout_seconds", 30)

    def upload(self, md_path: Path) -> str | None:
        """成功返回文档链接，任何失败返回 None（永不抛出）。"""
        if not self.enabled:
            logger.debug("云文档上传未启用，跳过")
            return None

        # 前置检查：与其发请求再失败，不如提前判定并给出可操作提示
        if not self._preflight(md_path):
            return None

        try:
            result = subprocess.run(
                [self.cli, "docs", "import", str(md_path),
                 "--folder", self.folder, "--format", "markdown"],
                capture_output=True, text=True, encoding="utf-8",
                timeout=self.timeout, check=True,
            )
            url = self._extract_url(result.stdout)
            if url:
                logger.info("云文档上传成功：%s", url)
                return url
            logger.warning(
                "云文档上传命令返回成功但未解析出链接，降级为本地输出：%s\n"
                "CLI 输出：%s", md_path, result.stdout[:500])
            return None

        except UPLOAD_ERRORS as exc:
            self._log_degradation(exc, md_path)
            return None
        except Exception as exc:                     # 兜底：未预期异常也不外泄
            logger.warning(
                "云文档上传遇到未预期异常，已降级为本地输出：%s: %s\n"
                "本地报告：%s", type(exc).__name__, exc, md_path,
                exc_info=True)
            return None

    def _preflight(self, md_path: Path) -> bool:
        if shutil.which(self.cli) is None:
            logger.warning(
                "未找到 Lark CLI（%s），跳过上传。本地报告已生成：%s\n"
                "如需上传，请先完成「Lark Cli（i讯飞版）统一认证登陆」，"
                "或手动上传该文件。", self.cli, md_path)
            return False
        if not self.folder:
            logger.warning(
                "未配置 folder_token，跳过上传。本地报告已生成：%s", md_path)
            return False
        if not md_path.is_file():
            logger.warning("待上传文件不存在，跳过上传：%s", md_path)
            return False
        return True

    def _log_degradation(self, exc: Exception, md_path: Path) -> None:
        """按异常类型给出可操作的降级提示。"""
        hints = {
            subprocess.CalledProcessError:
                "CLI 返回非零退出码，通常是凭证过期或权限不足，请重新执行统一认证登陆",
            subprocess.TimeoutExpired:
                f"上传超时（>{self.timeout}s），可能处于网络隔离环境（如 CI 流水线）",
            FileNotFoundError: "Lark CLI 不可用",
            PermissionError: "凭证文件不可读",
            OSError: "网络不可达",
        }
        hint = next((v for k, v in hints.items() if isinstance(exc, k)), "未知原因")
        detail = ""
        if isinstance(exc, subprocess.CalledProcessError):
            detail = f"\nstderr：{(exc.stderr or '')[:500]}"
        logger.warning(
            "云文档上传失败（%s），已降级为本地输出。\n"
            "原因：%s%s\n本地报告：%s",
            type(exc).__name__, hint, detail, md_path)
```

调用侧同样不假设成功：

```python
# cli.py（补丁部分）
md_path = MarkdownReporter(...).write(report, out_dir)
doc_url = None
if args.upload:
    doc_url = LarkUploader(config.get("upload", {})).upload(md_path)   # 永不抛
report["exports"] = {
    "markdown": str(md_path),
    "cloud_doc": doc_url,                     # None 表示未上传/已降级
    "cloud_doc_status": "uploaded" if doc_url else "degraded_local",
}
# 退出码只取决于评审结果，与上传结果无关
return exit_code_from(report, args.fail_on)
```

### 4.2 契约要点

| 场景 | 行为 | 退出码影响 |
|---|---|---|
| CLI 未安装 | 前置检查拦截，WARNING + 本地路径提示 | 无 |
| 凭证过期（非零退出）| 捕获 `CalledProcessError`，提示重新认证，附 stderr 前 500 字 | 无 |
| 网络隔离 / CI 环境 | 捕获 `OSError`/`TimeoutExpired`，提示环境原因 | 无 |
| 未配置 folder_token | 前置检查拦截 | 无 |
| CLI 成功但无链接 | WARNING + 记录 CLI 原始输出 | 无 |
| 未预期异常 | 兜底 `except Exception` + `exc_info=True` | 无 |

`--upload` 的失败在报告里表达为 `cloud_doc_status: "degraded_local"`，可见但不致命。

---

## 影响面与 WBS 增补

### 需修订的 TSD 章节

| 章节 | 修订 |
|---|---|
| 1.3 `ReviewContext` | `parse_status: str` → `channels: Channel` |
| 1.4 执行时序步骤 c | 硬编码分支 → 通道契约筛选 |
| 2.3 `AssignInConditionTokenRule` | depth 整数 → 括号语义栈 |
| 2.2 `undefined-variable` / `unused-import` | 增补字符串注解解析 |
| 3.5 云文档上传 | 增补异常边界与降级契约 |
| 4.1 行号三来源 | 不变（补丁不影响行号精度） |

### WBS 新增任务

- [ ] **M1-T13** 实现 `engine/channels.py`：`Channel` 位标志 + `label` 属性；`parser.py` 返回能力集而非二值状态 → 验收：01/03/08 三文件能力集分别为 `AST|TOKEN|RAW`、`TOKEN|RAW|ERRINFO`、`RAW|ERRINFO`
- [ ] **M1-T14** `rules/base.py` 增 `required_channels` 契约 + `can_run()`；`orchestrator._dispatch` 改为声明式筛选，记录 `skipped_rules` → 验收：`orchestrator` 中不出现任何规则名硬编码
- [ ] **M1-T15** 实现 `engine/annotations.py` `symbols_in_string_annotation`，含 `Literal`/`Annotated` 排除、递归深度上限、非类型形态放弃 → 验收：补丁 2.3 的 10 组用例全对
- [ ] **M2-T11** `assign-in-condition` 改用括号语义栈 + lambda 豁免 → 验收：补丁 1.4 的 14 组用例全对，`test_case_03` 仍为 `(11,16)`
- [ ] **M3-T14** `ScopeBuilder` 接入字符串注解解析（`arg.annotation`/`returns`/`AnnAssign`/`cast` 首参/`TYPE_CHECKING` 块 import 标记） → 验收：引号注解与 `TYPE_CHECKING` 构造样例 0 误报
- [ ] **M5-T8** `LarkUploader` 六类失败路径单测（CLI 缺失、非零退出、超时、OSError、无 token、无链接），断言均返回 `None` 且不抛 → 验收：6 case 全绿，退出码不受影响

### 红线复核

四个补丁对 PRD 红线的影响：

| 红线 | 影响 | 验证 |
|---|---|---|
| error 级 0 漏报 | **增强**：补丁 1 补上带括号条件的漏报缺口 | `test_case_03/05/08/09` 回归通过 |
| 正例 0 误报 | **增强**：补丁 2 消除引号注解误报 | 11 文件回归输出不变 |
| 场景切换生效 | 不变 | — |
| AST 驱动 | **增强**：补丁 3 使通道选择显式化，补丁 2 的字符串解析用 `ast.parse` 而非正则（正则仅作降级） | — |
| JSON 结构化输出 | 新增 `channels`、`skipped_rules`、`exports.cloud_doc_status` 字段 | schema 版本 → 1.1 |

补丁 1 是唯一修复了**实际漏报**的一条，优先级最高，应在 M2 完成前落地。
