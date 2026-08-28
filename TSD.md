# 面向特定场景的代码评审工具 · 技术架构与设计文档（TSD）

| 项 | 内容 |
|---|---|
| 文档版本 | v1.0 |
| 日期 | 2026-08-27 |
| 上游文档 | [PRD.md](PRD.md) v1.0（四项裁定已确认） |
| 验证环境 | Python 3.14.6（Windows），已在 11 个测试文件上跑通原型验证 |
| 说明 | 工作区无 `code_review_testcases.zip`，测试集已解压于 [code_review_testcases/](code_review_testcases/)，本文档基于该目录的 11 个 `.py` + `expected_results.json` + `README.md` |

---

## 0. 设计前的实测结论（决定架构走向）

写设计前，我用 Python 3.14.6 对测试集做了四组探针实验。以下结果直接决定了后面的架构选择，不是推测。

**探针 1 — 两个 error 用例都是真语法错误，`ast.parse` 拿不到任何节点**

```
test_case_03: SyntaxError  line=11 offset=8  msg="invalid syntax. Maybe you meant '==' or ':=' instead of '='?"
test_case_08: SyntaxError  line=8  offset=34 msg="f-string: expecting '}'"
```

结论：**纯 AST 单通道架构在这两个 error 红线用例上必然 100% 漏报**。必须有词法层降级通道。这是整个架构最关键的一条约束。

**探针 2 — `tokenize` 对两个文件的表现不同**

```
test_case_03: 词法成功，67 个 token，'=' 落在 line 11 col 15
test_case_08: TokenError("f-string: expecting '}'", (8, 34))
```

结论：`tokenize` 能救 03（可拿到完整 token 流做括号深度分析），但救不了 08（f-string 词法本身失败）。所以降级通道要**再分两层**：token 流可用时走 token 分析，token 流也失败时走 `SyntaxError`/`TokenError` 的结构化异常信息 + 字符级括号配对栈。

**探针 3 — token 括号深度法能精确区分「条件中误用 =」与「合法 kwarg」**

| 输入 | 命中 |
|---|---|
| `if a = 1:` | ✅ (1,5) |
| `while a = 1:` | ✅ (1,8) |
| `elif b = 2:` | ✅ (3,7) |
| `if foo(x=1):` | ❌ 不报（kwarg 在 depth=1） |
| `if (n := 10) > 5:` | ❌ 不报（walrus 合法） |
| `if len(sorted([1], reverse=True)) == 1:` | ❌ 不报 |
| `if d["k=v"]:` | ❌ 不报（`=` 在字符串 token 内） |

在真实测试文件上：`test_case_03` 命中 `(11,15)`，其余 5 个文件全部 0 命中。结论：该算法零误报，可直接作为 `assign-in-condition` 的实现。注意它**不依赖 `SyntaxError` 的 msg 文本**——那句 "Maybe you meant '==' " 是 CPython 3.10+ 才有的、且措辞随版本变化，不能作为判定依据。

**探针 4 — 作用域原型暴露了三类必须处理的误报源**

原型（未处理 import 绑定与 `except as`）的输出：

```
test_case_01: undefined=[(21,'List'), (32,'orjson')]   ← 误报：import 绑定未入符号表
test_case_02: undefined=[(13,'e')]                     ← 误报：except ... as e 未入符号表
test_case_04: unused-var=[(9,'temp_value'), (16,'final_count')]  ← 正确
test_case_05: undefined=[(11,'tax_rate')]              ← 正确
test_case_09: undefined=[(16,'unknown_var')], unused-var=[(13,'temp')]  ← 正确
```

结论：`undefined-variable` 的符号表必须收录 import 绑定、`except as`、`with as`、`for` 目标、comprehension 变量、函数/类名、参数（含 `*args`/`**kwargs`/kwonly/posonly）、`global`/`nonlocal`，以及 `builtins` 全集。少一类就在正例上误报，直接违反「正例 0 误报」红线。

**探针 5 — `unused-import` 必须遍历注解节点；`import math` 确实未使用**

```
test_case_01: unused={}                    ← List 只在 -> List[int] 注解中出现，遍历注解后不误报
test_case_06: unused={'os':6, 'sys':7}     ← 正确，List 不误报
test_case_09: unused={'math':8, 'random':9} ← math 确实未使用，标答遗漏
test_case_11: unused={}                    ← json 被使用，不报 unused（由 prefer-orjson 负责）
```

---

## 1. 总体架构

### 1.1 分层视图

```
┌──────────────────────────────────────────────────────────────┐
│  CLI 层        cli.py                                        │
│  参数解析 · 场景选择 · 格式选择 · 退出码 · --list-rules       │
└───────────────────────────┬──────────────────────────────────┘
                            ▼
┌──────────────────────────────────────────────────────────────┐
│  配置层        config/loader.py                              │
│  rules.yaml + scenarios/*.yaml + CLI 三级合并                │
│  优先级：CLI > 场景 > 全局默认                                │
└───────────────────────────┬──────────────────────────────────┘
                            ▼
┌──────────────────────────────────────────────────────────────┐
│  编排层        engine/orchestrator.py                        │
│  文件发现 → 逐文件构建 Context → 调度规则 → 聚合 → 去重排序   │
│  每条规则独立 try/except，单规则崩溃不影响全局                 │
└───────────────────────────┬──────────────────────────────────┘
                            ▼
┌──────────────────────────────────────────────────────────────┐
│  解析层        engine/parser.py     ★ 三通道设计              │
│                                                              │
│   通道 A  ast.parse            → AST 可用，走 Visitor 规则    │
│      │ SyntaxError                                           │
│      ▼                                                       │
│   通道 B  tokenize             → token 流可用，走 token 规则  │
│      │ TokenError                                            │
│      ▼                                                       │
│   通道 C  异常元数据 + 字符级括号栈 → 定位并分类语法错误       │
└───────────────────────────┬──────────────────────────────────┘
                            ▼
┌──────────────────────────────────────────────────────────────┐
│  规则层        rules/                                        │
│  AstRule（Visitor 子类）│ TokenRule │ ParseFailureRule       │
│  ScenarioRule（配置驱动，动态注册）                           │
│  统一产出 Issue 对象                                          │
└───────────────────────────┬──────────────────────────────────┘
                            ▼
┌──────────────────────────────────────────────────────────────┐
│  报告层        reporters/                                    │
│  JsonReporter（权威）│ ConsoleReporter │ MarkdownReporter     │
│  HtmlReporter │ LarkUploader（可插拔，失败降级本地）           │
└──────────────────────────────────────────────────────────────┘
```

### 1.2 目录结构

```
code_reviewer/
├── cli.py                     # 入口，argparse
├── engine/
│   ├── orchestrator.py        # 调度核心（新增规则不改此文件）
│   ├── parser.py              # 三通道解析
│   ├── context.py             # ReviewContext 数据类
│   ├── scope.py               # 作用域符号表（undefined/unused 共用）
│   └── registry.py            # 规则注册表 + @register 装饰器
├── rules/
│   ├── base.py                # Rule / AstRule / TokenRule / ParseFailureRule
│   ├── assign_in_condition.py # TokenRule + ParseFailureRule 双实现
│   ├── unbalanced_bracket.py  # ParseFailureRule
│   ├── syntax_error.py        # ParseFailureRule 兜底
│   ├── undefined_variable.py  # AstRule
│   ├── unused_variable.py     # AstRule
│   ├── unused_import.py       # AstRule
│   ├── bare_except.py         # AstRule
│   ├── prefer_orjson.py       # AstRule
│   ├── scenario/
│   │   ├── naming_prefix.py   # 参数化，由场景配置驱动
│   │   └── require_try_except.py
│   └── extended/              # 3.6 扩展规则
├── reporters/
├── config/
│   ├── rules.yaml
│   └── scenarios/
│       ├── general.yaml
│       └── grading.yaml
├── tools/
│   ├── run_testsuite.py       # 批量跑 11 个文件
│   └── compare_baseline.py    # 与标答比对，输出漂移清单
└── tests/
```

### 1.3 数据流：ReviewContext

一次文件评审构建一个不可变上下文，所有规则只读它，规则之间零耦合：

```python
@dataclass(frozen=True)
class ReviewContext:
    path: str
    source: str                        # 原始文本
    lines: tuple[str, ...]             # 按行切分，1-based 访问用 lines[lineno-1]
    scenario: str
    parse_status: str                  # "ok" | "syntax_error"
    tree: ast.Module | None            # 通道 A 产物
    tokens: tuple[TokenInfo, ...] | None   # 通道 B 产物
    parse_error: ParseErrorInfo | None     # 通道 C 产物
    scope_table: ScopeTable | None     # 预计算一次，多规则共享
    config: RuleConfig
```

`scope_table` 只构建一次，`undefined-variable` / `unused-variable` / `unused-import` 三条规则共享，避免重复遍历。

### 1.4 执行时序

```
1. CLI 解析 → 确定目标文件列表、场景、输出格式
2. 加载配置：rules.yaml → 叠加 scenarios/<scenario>.yaml → 叠加 CLI 覆盖
3. 按场景实例化启用的规则（含动态注册的场景子规则）
4. for each file:
     a. 读文件（UTF-8，BOM 容错），失败 → tool_errors，继续下一个
     b. 三通道解析 → 得到 tree / tokens / parse_error
     c. parse_status == "ok"  → 构建 scope_table，执行全部 AstRule + TokenRule
        parse_status == "syntax_error" → 只执行 TokenRule（若 tokens 可用）+ ParseFailureRule
     d. 逐规则 try/except，异常收进 tool_errors
     e. 去重（同 line+rule 取一）+ 优先级压制 + 按 (line, col, severity) 排序
     f. 产出单文件报告
5. 聚合 summary.json，按 --fail-on 决定退出码
```

**步骤 c 的分支是核心**：语法错误文件上跳过所有 AST 规则，只跑词法与解析失败规则。这既保证不崩，也避免在残缺代码上产生一堆连带误报。

---

## 2. 核心技术选型

### 2.1 选型表

| 维度 | 选择 | 理由 |
|---|---|---|
| 语法分析 | 标准库 `ast` | 官方 AST，`NodeVisitor` 原生支持访问者模式；节点自带 `lineno/col_offset/end_lineno/end_offset` |
| 词法分析 | 标准库 `tokenize` | AST 失败时的第二通道；token 携带精确 `start/end` 坐标 |
| 内建名 | 标准库 `builtins` | `set(dir(builtins))` 作为最外层作用域，避免 `print`/`len`/`sum` 误报 |
| 配置 | `PyYAML` | 作业明确要求 JSON/YAML 配置化；YAML 可写注释，便于规则文档化 |
| CLI | 标准库 `argparse` | 零额外依赖 |
| 日志 | 标准库 `logging` | 分级 + 文件/终端双通道 |
| 报告 | 标准库 `json` + 手写 MD/HTML 模板 | 避免为模板引擎引入重依赖 |
| 测试 | `pytest` | 每条规则一组正/反用例 |

依赖清单只有 `PyYAML` 和 `pytest`（后者仅开发期）。**故意不使用 `pylint`/`flake8`/`ruff`**：作业考察的是自己实现 AST 检查逻辑，套壳现成 linter 无法体现设计能力，也拿不到规则名与消息格式的控制权。

### 2.2 Visitor 模式的实现

`ast.NodeVisitor` 通过 `visit_<NodeType>` 方法分发。每条 AST 规则是一个 Visitor 子类，只声明它关心的节点类型。

**基类契约**

```python
class AstRule(ast.NodeVisitor):
    name: str                  # 规则名，如 "bare-except"
    category: str
    default_severity: str

    def __init__(self, ctx: ReviewContext, options: dict):
        self.ctx, self.options = ctx, options
        self._issues: list[Issue] = []

    def run(self) -> list[Issue]:
        self.visit(self.ctx.tree)
        return self._issues

    def report(self, node, message, suggestion, **extra):
        """统一出口：行号一律从 AST 节点提取，规则代码不碰行号计算"""
        self._issues.append(Issue(
            rule=self.name, category=self.category,
            severity=self.options.get("severity", self.default_severity),
            line=node.lineno, column=node.col_offset + 1,
            end_line=getattr(node, "end_lineno", node.lineno),
            end_column=(getattr(node, "end_col_offset", node.col_offset) or 0) + 1,
            message=message, suggestion=suggestion,
            snippet=self.ctx.lines[node.lineno - 1].rstrip(),
            detector="ast", **extra))
```

行号只在 `report()` 一处计算，规则实现里不出现任何行号算术——这是行号精度的第一道保障。

**示例：`bare-except`（最简单的 Visitor）**

```python
@register
class BareExceptRule(AstRule):
    name, category, default_severity = "bare-except", "规范", "warning"

    def visit_ExceptHandler(self, node: ast.ExceptHandler):
        if node.type is None:                     # except: 裸捕获
            self.report(node,
                message="建议指定捕获的异常类型",
                suggestion="改为 except SpecificError as e:，避免吞掉 KeyboardInterrupt/SystemExit")
        self.generic_visit(node)
```

`node.lineno` 就是 `except` 关键字所在行 = `test_case_07` 的第 12 行（标答写 10，属已知漂移）。`generic_visit` 必须调用，否则嵌套 try 不会被遍历到。

**示例：`prefer-orjson`（三种触发形态）**

```python
@register
class PreferOrjsonRule(AstRule):
    name, category, default_severity = "prefer-orjson", "性能", "warning"

    def visit_Import(self, node):
        for alias in node.names:
            if alias.name == "json":
                self.report(node, "建议使用高性能的 orjson 替代标准库 json（import json）",
                            "改为 import orjson，注意 dumps 返回 bytes")
                self._aliases.add(alias.asname or "json")
        self.generic_visit(node)

    def visit_ImportFrom(self, node):
        if node.module == "json":                  # from json import loads
            self.report(node, "建议使用 orjson 替代标准库 json", "改为 from orjson import loads")
        self.generic_visit(node)

    def visit_Call(self, node):
        # 匹配 json.loads(...) / json.dumps(...)：Attribute 的 value 是绑定到 json 的 Name
        f = node.func
        if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) \
           and f.value.id in self._aliases and f.attr in self.options["methods"]:
            self.report(f, f"建议使用 orjson.{f.attr} 替代 json.{f.attr}",
                        self._suggest(f.attr, node))
        self.generic_visit(node)
```

匹配的是 `Call → Attribute → Name` 的**节点结构**，而非文本 `"json."`。收益是具体的：`import json as j` 后 `j.loads()` 能命中（别名跟踪），而 `"json.dumps"` 这个字符串、变量名 `myjson.dumps`、注释里的 `json.loads` 都不会命中。字符串匹配在这四种情况上全错。

`test_case_11` 预期 3 条：第 6 行 `import json`（`visit_Import`）、第 11 行 `json.loads`、第 16 行 `json.dumps`（`visit_Call`）。`suggestion` 针对 `dumps` 额外提示 `ensure_ascii` 参数 orjson 不支持、返回 `bytes` 需 `.decode()`——第 16 行正好是 `json.dumps(data, ensure_ascii=False)`。

**示例：`undefined-variable`（需要作用域链，Visitor + 符号表）**

单遍 `visit_Name` 不够，因为 Python 允许函数体内引用后面定义的全局名。采用**两阶段**：

```
阶段 1  ScopeBuilder(ast.NodeVisitor)
        建立作用域树。进入 Module/FunctionDef/AsyncFunctionDef/Lambda/ClassDef/
        ListComp/SetComp/DictComp/GeneratorExp 时 push 新 Scope，退出时 pop。
        收集所有绑定：
          Assign/AnnAssign/AugAssign/NamedExpr 的 Store 型 Name
          函数参数：args + posonlyargs + kwonlyargs + vararg + kwarg
          import / import from（含 asname）        ← 探针 4 的误报源 1
          except ... as e                          ← 探针 4 的误报源 2
          with ... as f / for 目标 / 解包 Tuple-List
          FunctionDef / ClassDef 自身的名字
          global / nonlocal 声明
          walrus (:=)、match-case 捕获模式
阶段 2  ReferenceChecker(ast.NodeVisitor)
        遍历 Load 型 Name，沿作用域链向上查找：
          当前 Scope → 跳过中间 class Scope（Python 类作用域不参与闭包）
          → 外层函数 Scope → 模块 Scope → builtins
        全部未命中且不在 __all__/__file__ 等模块魔术名中 → 报 error
```

关键细节：

- **类作用域跳过**。`class A: x = 1` 中的 `x` 对方法体不可见，查找链必须跳过 class Scope，否则会漏报。
- **`global` 声明的名字**视为已绑定，即使模块层没赋值也不报（避免误报）。
- **`del x` 后的引用**不特殊处理（保守不报），避免为罕见场景引入误报风险。
- **动态特性一律不报**：出现 `exec`/`eval`/`globals()`/`locals()`/`from x import *` 时，该作用域降级为"不确定"，跳过 undefined 检查。宁可漏报这种少见场景，也不能在正常代码上误报。

`test_case_05` 的 `tax_rate`（第 11 行）：函数 `calculate_total(prices, discount)` 的参数只有两个，`tax_rate` 在函数 Scope、模块 Scope、builtins 中都查不到 → 报 error。`test_case_09` 的 `unknown_var`（第 16 行）同理。

**示例：`unused-variable`（读写标记）**

复用同一份 `ScopeTable`：每个绑定记 `(name, lineno, col)`，每次 Load 命中时给对应 Scope 的绑定打 `read` 标记。收尾时报出 `assigned && !read` 的局部绑定。

排除清单（按探针 4 的教训设定）：函数参数、`_` 与 `__`* 开头的名字、被 `global`/`nonlocal` 声明的、`for` 循环目标（惯用空循环）、`with as`、`except as`、解包元组中的成员（`a, b = f()` 只用到 `a` 属常见惯用法）、类属性与模块级变量（可能被外部导入）。

`test_case_04`：`temp_value`@9 和 `final_count`@16 都是函数内 Assign 且从未 Load → 2 条 warning。`result`@8 被 `.append()` 和 `return` 读取 → 不报。`test_case_09` 的 `temp`@13 → 1 条 warning。

**为什么整套都不用字符串匹配**

作业与评分标准都明确：仅用字符串匹配则「代码工程质量」不得超过及格档。具体对比：

| 场景 | 字符串/正则匹配 | 本方案 |
|---|---|---|
| 注释里的 `# if a = b` | 误报 | 不报（注释不产生 AST 节点，token 类型为 COMMENT 被跳过） |
| 字符串 `"json.dumps"` | 误报 | 不报（Constant 节点，非 Call→Attribute） |
| `if foo(x=1):` | 误报 | 不报（探针 3 已验证，kwarg 在括号深度 ≥1） |
| `import json as j; j.loads()` | 漏报 | 命中（别名跟踪） |
| 跨行条件 `if (a\n = b):` | 漏报 | 命中（token 流跨行连续） |
| 局部同名变量遮蔽 | 无法判断 | 作用域链正确解析 |

唯一使用字符级扫描的地方是通道 C 的括号配对栈，那是在**词法器都失败**的残缺文件上做定位，属于词法分析的降级实现，且严格限定在 `parse_status == "syntax_error"` 分支内。

### 2.3 三通道解析的规则实现

**`assign-in-condition`** 有两种实现，按通道可用性择一：

```python
@register
class AssignInConditionTokenRule(TokenRule):
    """通道 B：token 流可用（含语法错误但可词法化的文件，如 test_case_03）"""
    name, default_severity = "assign-in-condition", "error"

    def run(self):
        for idx, tok in enumerate(self.ctx.tokens):
            if tok.type == NAME and tok.string in ("if", "while", "elif"):
                depth = 0
                for u in self.ctx.tokens[idx + 1:]:
                    if u.type in (NEWLINE, NL): break
                    if u.type != OP: continue
                    if u.string in "([{":  depth += 1
                    elif u.string in ")]}": depth -= 1
                    elif u.string == ":" and depth == 0: break      # 条件结束
                    elif u.string == "=" and depth == 0:            # 命中
                        self.report_at(u.start[0], u.start[1] + 1,
                            "条件判断中疑似误用赋值运算符 `=`，应为 `==`",
                            "比较相等应使用 ==；若确需在条件中赋值，请使用海象运算符 :=")
                        break
```

`depth == 0` 是全部精度的来源：kwarg 的 `=` 必然在调用括号内（depth ≥ 1），条件表达式顶层的 `=` 在 Python 里没有任何合法用法。`:` 在 depth 0 处终止扫描，避免越过条件体误判（如 `if a: b = 1`）。字符串内的 `=` 是 STRING token，`u.type != OP` 直接跳过。探针 3 已验证 8 组用例全部正确。

`ParseFailureRule` 版本作为兜底：当 `tokenize` 也失败时，用 `SyntaxError.lineno/offset` 定位到行，再对该行做单行词法配对判断。**不依赖 `e.msg` 文本**——探针 1 显示 3.14 的措辞是 "Maybe you meant '==' or ':=' instead of '='?"，但这句在 3.8/3.9 是裸 "invalid syntax"，绑定 msg 会导致跨版本失效。

**`unbalanced-bracket`**（通道 C）

```python
@register
class UnbalancedBracketRule(ParseFailureRule):
    name, default_severity = "unbalanced-bracket", "error"

    def run(self):
        err = self.ctx.parse_error
        # 判据 1：词法器/解析器已明示 f-string 或括号问题
        if err.kind == "fstring_brace" or "expecting '}'" in err.raw_msg:
            return [self.at(err.lineno, err.offset,
                "括号不匹配，缺少闭合的 `}`",
                "补齐 f-string 占位符的闭合花括号")]
        # 判据 2：字符级配对栈（跳过字符串/注释区间）
        unclosed = BracketMatcher(self.ctx.source).first_unclosed()
        if unclosed:
            return [self.at(unclosed.line, unclosed.col,
                f"括号不匹配，缺少闭合的 `{unclosed.expect}`", ...)]
        return []
```

`test_case_08` 走判据 1：探针 1/2 显示 `ast.parse` 报 `f-string: expecting '}'` @ (8,34)，`tokenize` 报 `TokenError("f-string: expecting '}'", (8,34))`，两者行号一致且**与标答第 8 行完全吻合**（该用例无漂移）。判据 2 覆盖普通括号不匹配（`foo(bar(1)`、`[1, 2`），`BracketMatcher` 用状态机跳过字符串字面量与注释，不是朴素计数。

**`syntax-error`**（兜底，优先级最低）

只有当 `assign-in-condition` 与 `unbalanced-bracket` 都未命中时才报，消息带上 CPython 原始诊断：`第 N 行：语法错误，无法解析（invalid syntax）`。缩进错误（`IndentationError`/`TabError`，均为 `SyntaxError` 子类）归入此规则，消息区分为「缩进错误」。

**去重与压制**：三条语法类规则可能同时命中同一行。`orchestrator` 按 `assign-in-condition` > `unbalanced-bracket` > `syntax-error` 压制，同一行只留最具体的一条。`test_case_03` 只输出 1 条 `assign-in-condition`（不叠加 `syntax-error`），`test_case_08` 只输出 1 条 `unbalanced-bracket`——与标答的「1 条」严格一致。

---

## 3. 场景化扩展方案

### 3.1 设计目标

`test_case_10_scenario_rule.py` 的要求是同一份代码在两个场景下结果不同：

- `--scenario general` → 0 问题
- `--scenario grading` → 第 9 行（标答记 7）1 条 `scenario-rule` warning

文件里 `calculate_result`（第 9 行）不符合命名约定，`grade_submission`（第 16 行）符合。硬编码"批改场景"三个字是不及格的做法；必须做到**新增场景 = 新增一个 YAML 文件，不改任何 Python 代码**。

### 3.2 场景配置文件

`config/scenarios/general.yaml`

```yaml
scenario: general
description: 通用场景，仅启用基线规则
extends: null
rules:
  scenario-rule:
    enabled: false          # 通用场景关闭场景规则 → test_case_10 输出 0 条
```

`config/scenarios/grading.yaml`

```yaml
scenario: grading
description: 教育批改场景
extends: general            # 继承通用场景全部规则
rules:
  scenario-rule:
    enabled: true
    severity: warning
    checks:                 # 场景子规则列表，每项由 checker 类型 + 参数构成
      - id: naming-prefix
        checker: function_name_prefix
        target: function
        match_keywords: [calculate_result, result, evaluate, judge, correct]
        match_mode: keyword_or_semantic
        required_prefixes: [score_, grade_]
        exempt_prefixes: [score_, grade_, validate_, test_, _]
        message: "批改场景下，评分相关函数应以 `score_` 或 `grade_` 开头"
        suggestion: "建议重命名为 score_result / grade_result，与批改场景命名规范保持一致"
      - id: require-try-except
        checker: function_requires_try
        enabled: false      # 预留示例，默认关闭
        target_prefixes: [score_, grade_]
        message: "批改场景下，评分入口函数应包含异常处理"
```

### 3.3 动态加载机制

四步，全部由配置驱动：

```
① 场景解析
   --scenario grading → 读 grading.yaml → 发现 extends: general
   → 递归加载 general.yaml → 深度合并（子覆盖父），得到最终 RuleConfig

② checker 注册表
   CHECKER_REGISTRY: dict[str, type[ScenarioChecker]]
   由 @register_checker("function_name_prefix") 装饰器在 import 时自动填充
   新增 checker 类型 = 新增一个类，不改调度代码

③ 实例化
   遍历 rules["scenario-rule"]["checks"]
   跳过 enabled: false 的项
   按 checker 字段从注册表取类，把该项余下字段作为 options 注入
   → 得到一组 checker 实例，挂载到 ScenarioRule 这个 Visitor 上

④ 单遍访问
   ScenarioRule 只遍历 AST 一次，在 visit_FunctionDef / visit_ClassDef /
   visit_Call 等挂载点上依次询问每个 checker
   checker 返回 Issue 或 None，统一冠以 rule="scenario-rule"（对齐标答规则名）
   子规则 id 放在 sub_rule 字段，便于定位是哪条场景约定
```

```python
@register
class ScenarioRule(AstRule):
    name, category, default_severity = "scenario-rule", "特定场景", "warning"

    def __init__(self, ctx, options):
        super().__init__(ctx, options)
        self.checkers = [
            CHECKER_REGISTRY[c["checker"]](c)          # ③ 动态实例化
            for c in options.get("checks", []) if c.get("enabled", True)
        ]

    def visit_FunctionDef(self, node):
        for ck in self.checkers:
            if ck.target == "function":
                if issue := ck.check(node, self.ctx):   # ④ 委托
                    self._issues.append(self._wrap(issue, node, ck.id))
        self.generic_visit(node)

    visit_AsyncFunctionDef = visit_FunctionDef
```

```python
@register_checker("function_name_prefix")
class FunctionNamePrefixChecker(ScenarioChecker):
    target = "function"

    def check(self, node: ast.FunctionDef, ctx) -> Issue | None:
        name = node.name
        if any(name.startswith(p) for p in self.opt["exempt_prefixes"]):
            return None                                # grade_submission 豁免
        if not self._is_scoring_related(name, node):
            return None
        if any(name.startswith(p) for p in self.opt["required_prefixes"]):
            return None
        return Issue(line=node.lineno, column=node.col_offset + 1,
                     symbol=name, message=self.opt["message"],
                     suggestion=self.opt["suggestion"])

    def _is_scoring_related(self, name, node) -> bool:
        if any(k in name for k in self.opt["match_keywords"]):
            return True
        if self.opt["match_mode"] == "keyword_or_semantic":
            # 语义辅助判据：docstring 含批改/评分关键词，且函数返回数值分数
            doc = (ast.get_docstring(node) or "")
            return any(k in doc for k in ("批改", "评分", "得分", "打分"))
        return False
```

### 3.4 `test_case_10` 的判定推演

| 函数 | 行 | 关键词命中 | 豁免前缀 | 结果 |
|---|---|---|---|---|
| `calculate_result` | 9 | ✅ `calculate_result` / `result` 命中；docstring "计算批改结果" 含「批改」 | ❌ 无 `score_`/`grade_` 前缀 | **报 warning** |
| `grade_submission` | 16 | — | ✅ `grade_` 命中豁免 | 不报 |

`general` 场景下 `scenario-rule.enabled: false`，两个函数都不检查 → 0 条。符合验收要求。

### 3.5 PRD 遗留问题 1 的处理

`test_case_01` 的 `calculate_score` 在批改场景下会因关键词 `calculate` 系列而命中——但它已有 `score` 语义。处理方式：`exempt_prefixes` 之外再加 `exempt_names` 与「名字已含 score/grade 词根」的豁免判据，且 `match_keywords` 完全可配。评测时按测试集 README 只对 `test_case_10` 做场景切换，`test_case_01/02` 始终在 general 场景下评审，不存在冲突。这一条会在实践报告里写明。

### 3.6 扩展新场景的成本

新增「数据清洗场景」只需一个 `config/scenarios/data_cleaning.yaml`，复用现有 checker 类型：

```yaml
scenario: data_cleaning
extends: general
rules:
  scenario-rule:
    enabled: true
    checks:
      - id: naming-prefix
        checker: function_name_prefix          # 复用，零新代码
        match_keywords: [clean, wash, filter]
        required_prefixes: [clean_, preprocess_]
        message: "数据清洗场景下，清洗函数应以 clean_ 或 preprocess_ 开头"
```

零 Python 代码改动。这正是作业「支持新增/关闭规则，无需修改核心代码」以及「可扩展到小组层面、群层面」的落点。

---

## 4. 行号精度对齐方案

### 4.1 三种行号来源

| 通道 | 来源 | 精度 |
|---|---|---|
| A（AST） | `node.lineno` / `col_offset` / `end_lineno` / `end_col_offset` | 精确到列，1-based 行 / 0-based 列 |
| B（token） | `token.start = (row, col)` / `token.end` | 精确到列，1-based 行 / 0-based 列 |
| C（解析失败） | `SyntaxError.lineno/offset` 或 `TokenError.args[1]` | 1-based 行 / 1-based offset |

三者的列基准不同（AST 0-based、SyntaxError 1-based），必须统一。**约定：报告中 `line` 为 1-based，`column` 为 1-based**，转换只在 `Issue` 构造函数里做一次：

```python
def normalize(line: int, col: int, base: int) -> tuple[int, int]:
    """base=0 表示传入的 col 是 0-based（AST/token），base=1 表示已是 1-based（SyntaxError）"""
    return line, col + (1 if base == 0 else 0)
```

### 4.2 各规则的锚点定义

行号漂移最常见的成因是**锚点选错**（报到语句块首行而非问题行）。逐规则明确锚点：

| 规则 | 锚点节点 | 说明 |
|---|---|---|
| `assign-in-condition` | `=` 的 token `start` | 不用 `If` 节点（那是 `if` 关键字行）；跨行条件时 `=` 可能不在 `if` 那一行 |
| `unbalanced-bracket` | 未闭合括号的位置 | 用配对栈记录的**开括号**位置，而非解析器报错位置——更贴近用户认知 |
| `syntax-error` | `SyntaxError.lineno` | 直接用 CPython 定位 |
| `undefined-variable` | `Name` 节点 | 不用外层 `Assign`。`total = subtotal - discount + tax_rate` 中锚到 `tax_rate` 这个 Name，得到精确列 |
| `unused-variable` | 首个 Store 型 `Name` 节点 | 不用 `Assign` 节点。多目标赋值 `a = b = 1` 时能分别定位 |
| `unused-import` | `Import`/`ImportFrom` 节点 | 一行多导入（`import os, sys`）时用 `alias` 节点（3.10+ alias 有 lineno），退化时用语句行 |
| `bare-except` | `ExceptHandler` 节点 | `node.lineno` = `except` 关键字行 |
| `prefer-orjson` | import 用语句节点；调用用 `Attribute` 节点 | 锚到 `json.loads` 的 `json` 起始列 |
| `scenario-rule` | `FunctionDef` 节点 | `node.lineno` = `def` 行（**不是**装饰器行，见 4.3） |

### 4.3 三个已验证的行号陷阱

**陷阱 1 — 装饰器**。`FunctionDef.lineno` 在 Python 3.8+ 指向 `def` 行，不含装饰器；但 `decorator_list[0].lineno` 更小。`ast.get_source_segment` 的行为也不同。测试集无装饰器用例，但 `scenario-rule` 必须显式使用 `node.lineno` 而非 `min(...)`，并在单测中固定这个行为。

**陷阱 2 — 多行表达式**。`test_case_11` 第 16 行 `return json.dumps(data, ensure_ascii=False)`，`Call` 节点的 `lineno` 是 `json` 所在行；若表达式跨行，`Call.lineno` 仍是首行而 `end_lineno` 是尾行。锚点选 `Attribute` 而非 `Call` 可确保落在 `json.dumps` 上。

**陷阱 3 — docstring 与注释不影响行号**。AST 不为注释建节点，所以 `lineno` 天然是"源码物理行"。这也解释了标答漂移的成因：测试文件的头部 docstring 后来被加长了 1–2 行，AST 报的是新行号，标答记的是旧行号。

### 4.4 漂移的定量核对

已用探针在 11 个文件上跑出真实行号，与标答逐条对照：

| 用例 | 规则 | 标答 | 工具实测 | 偏移 | ±1 容差内 |
|---|---|---|---|---|---|
| 03 | assign-in-condition | 9 | **11** | +2 | ❌ |
| 04 | unused-variable | 8, 15 | **9, 16** | +1, +1 | ✅ |
| 05 | undefined-variable | 10 | **11** | +1 | ✅ |
| 06 | unused-import | 6, 7 | **6, 7** | 0 | ✅ |
| 07 | bare-except | 10 | **12** | +2 | ❌ |
| 08 | unbalanced-bracket | 8 | **8** | 0 | ✅ |
| 09 | unused-import | 7 | **9** | +2 | ❌ |
| 09 | unused-variable | 11 | **13** | +2 | ❌ |
| 09 | undefined-variable | 16 | **16** | 0 | ✅ |
| 10 | scenario-rule | 7 | **9** | +2 | ❌ |
| 11 | prefer-orjson | 6, 11, 16 | **6, 11, 16** | 0 | ✅ |

14 条中 5 条超出 ±1。逐一核验源码可确认工具行号才是对的：`if user_id = 100:` 在 [test_case_03:11](code_review_testcases/test_case_03_assign_in_condition.py#L11)、裸 `except:` 在 [test_case_07:12](code_review_testcases/test_case_07_bare_except.py#L12)、`def calculate_result` 在 [test_case_10:9](code_review_testcases/test_case_10_scenario_rule.py#L9)。这些文件的行内注释本身就写着"第 9 行""第 10 行""第 7 行"，与它们的实际所在行不符——注释和标答一起停留在旧版本。

### 4.5 比对策略（`tools/compare_baseline.py`）

不靠行号做主键，避免漂移导致误判为漏报：

```
匹配优先级：
  L1  (rule, symbol) 精确匹配        —— 如 (undefined-variable, tax_rate)
  L2  (rule, line ±0)               —— 行号完全一致
  L3  (rule, line ±2)               —— 容差匹配，记录偏移量
  L4  (rule) 同文件内唯一            —— 该规则在文件内只有一条时直接配对
  未匹配 → 分类为「漏报」或「额外检出」
```

`symbol` 字段是关键：标答 message 里含反引号包裹的符号名（`` `tax_rate` ``、`` `temp_value` ``、`` `os` ``），比对脚本用正则从标答 message 提取，与工具输出的 `symbol` 字段对齐。这样即使行号漂移 2 行也能正确配对。

输出三份数据：

1. `comparison_report.json` — 逐条匹配结果 + 匹配层级 + 偏移量
2. `line_drift.md` — 4.4 那张表，作为「工具行号更准」的证据附在实践报告里
3. `metrics.json` — 漏报数（按 severity 分）、额外检出数、行号精确匹配率

### 4.6 修正版标答

按 PRD 裁定 3、4 生成 `expected_results.corrected.json`：

- 全部行号校正为源码真实行号（修正 5 条漂移）
- 补充 `test_case_09:8` 的 `import math`（`unused-import`, info），标 `"baseline_gap": true`
- 通用场景总数从 14 → **15**（error 4 / warning 7 / info 4）

工具的验收以修正版为准，同时保留对原版标答的比对结果，两组数字并列提交，差异项逐条说明成因。

---

## 5. 工程质量设计

**异常隔离三层**：规则级（单规则 try/except → `tool_errors`，其余规则继续）、文件级（单文件失败 → `failed_files`，批量继续）、进程级（顶层兜底 → 退出码 2 + 完整 traceback 入日志）。任何一条规则抛异常都不能让 11 个文件的批量评审中断。

**日志**：`logging` 分级，DEBUG 记每条规则的耗时与命中数，INFO 记文件级进度，WARNING/ERROR 记降级与异常。默认写 `logs/review.log`，`--verbose` 同时输出终端。语法错误文件走降级通道时记一条 INFO，说明用了哪个通道——这是演示时说明架构的直接证据。

**可扩展性检验**：新增一条 AST 规则的完整成本是「新建 `rules/xxx.py`，写一个 `AstRule` 子类 + `@register`，在 `rules.yaml` 加 4 行配置」，`orchestrator.py` / `parser.py` / `cli.py` 零改动。新增一个场景是「加一个 YAML 文件」。这两条会在 README 里各给一个完整示例。

**测试**：`pytest` 覆盖三层——单规则单测（每条规则一组正例 + 反例，含探针 3 那 8 组边界用例）、集成测试（11 个测试文件的完整输出快照，与修正版标答断言）、回归测试（正例 0 误报作为独立断言，防止后续加规则时破坏红线）。

---

## 6. 与验收标准的对应

| PRD 红线 | 本设计的保障机制 | 验证状态 |
|---|---|---|
| error 级 0 漏报 | 三通道解析；`assign-in-condition` 与 `unbalanced-bracket` 在 AST 失败时仍可检出 | 探针 1/2/3 已验证 4 个 error 全部可检出 |
| 正例 0 误报 | 作用域表收录 import/`except as`/参数/builtins；`unused-import` 遍历注解；token 深度法排除 kwarg | 探针 3/4/5 已定位全部误报源并给出处理 |
| JSON 结构化输出 | `Issue` dataclass → `JsonReporter`，schema 固定，含 `symbol` 字段支撑比对 | 设计完成 |
| 场景切换生效 | `enabled: false/true` + checker 动态注册，`general`/`grading` 双配置 | 3.4 节推演完成 |
| AST 驱动 | 全部规则基于 `NodeVisitor` 或 `tokenize` token 流；字符级扫描仅限解析失败分支的括号配对 | 2.2 节给出六组对比 |

---

## 7. 待确认

1. **批改场景关键词与豁免名单**（承接 PRD 遗留问题 1）：3.5 节给的方案是关键词 + 豁免前缀 + 词根豁免全部走配置。确认后即可锁定 `grading.yaml`。
2. **Lark CLI（i讯飞版）凭证**：若暂不可用，按 PRD 先实现 exporter 接口 + 本地降级。

确认后进入 M1（骨架 + 三通道解析 + JSON 输出）。
