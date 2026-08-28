# 开发任务清单（WBS）· 面向特定场景的代码评审工具

| 项 | 内容 |
|---|---|
| 版本 | v1.0 / 2026-08-27 |
| 上游 | [PRD.md](PRD.md) v1.0 · [TSD.md](TSD.md) v1.0 |
| 测试集 | [code_review_testcases/](code_review_testcases/) 11 个 `.py` + `expected_results.json` |
| 环境 | Python 3.14.6 / Windows / 依赖仅 `PyYAML`（运行）+ `pytest`（开发） |
| 用法 | 每个模块含「任务项 → 交付物 → 验收」，模块末尾有一道 Gate，Gate 不过不进下一模块 |

规则总数 9 条基线 + 5 条扩展。`scenario-rule` 为 warning 级，归入 M3。

---

## M0 环境初始化与基础配置加载

- [ ] **M0-T1** 建目录骨架：`code_reviewer/{engine,rules,reporters,config,tools,tests}`，全部加 `__init__.py` → 验收：`python -c "import code_reviewer"` 成功
- [ ] **M0-T2** 写 `pyproject.toml`：项目元信息、`requires-python>=3.9`、`dependencies=["PyYAML>=6.0"]`、`[project.scripts] code-review=code_reviewer.cli:main` → 验收：`pip install -e .` 后 `code-review --help` 可执行
- [ ] **M0-T3** 写 `requirements.txt`（运行期）与 `requirements-dev.txt`（`pytest`、`pytest-cov`），版本全部**精确固定** → 验收：净环境 `pip install -r` 一次装成
- [ ] **M0-T4** 定义 `engine/models.py`：`Issue`、`ParseErrorInfo`、`RuleConfig`、`ReviewContext`、`Severity` 枚举，全部 `@dataclass(frozen=True)`，`Issue` 含 `rule/category/severity/line/column/end_line/end_column/symbol/message/suggestion/snippet/detector/confidence/sub_rule/baseline_gap` → 验收：`Issue.to_dict()` 输出键序稳定
- [ ] **M0-T5** 写 `config/rules.yaml`：9 条基线 + 5 条扩展规则的默认 `enabled/severity/category/options` → 验收：14 条规则键齐全，`prefer-orjson.options.methods` 含 `loads/dumps/load/dump`
- [ ] **M0-T6** 写 `config/scenarios/general.yaml`（`scenario-rule.enabled: false`）与 `grading.yaml`（`extends: general`，含 `naming-prefix` 与 `require-try-except` 两个 check） → 验收：TSD 3.2 的字段全部落地
- [ ] **M0-T7** 实现 `config/loader.py`：YAML 加载 + `extends` 递归继承 + 深度合并 + 三级优先级（CLI > 场景 > 全局）+ schema 校验（未知规则名/非法 severity 报错） → 验收：`load("grading")` 结果中 `bare-except` 继承自 general 且 `scenario-rule.enabled is True`
- [ ] **M0-T8** 实现 `engine/logging_setup.py`：分级日志，默认写 `logs/review.log`（自动建目录、UTF-8），`--verbose` 加终端 handler → 验收：跑一次后日志文件含 INFO 行且中文不乱码
- [ ] **M0-T9** 单测 `tests/test_config_loader.py`：继承链、深度合并、优先级覆盖、非法配置报错 4 组 → 验收：4 case 全绿

**Gate M0**：`pip install -e .` 通过；`load_config("general")` 与 `load_config("grading")` 均返回合法配置且 `scenario-rule.enabled` 分别为 `False`/`True`。

---

## M1 AST 核心解析器与基类规则引擎

- [ ] **M1-T1** 实现 `engine/parser.py` 通道 A：`ast.parse(source, filename)`，成功则 `parse_status="ok"` + `tree` → 验收：9 个可解析文件全部 ok
- [ ] **M1-T2** 通道 B：`tokenize.generate_tokens` 产出 token 元组（无论 A 是否成功都尝试，供 TokenRule 复用） → 验收：`test_case_03` 得 67 个 token，`test_case_08` 抛 `TokenError` 被捕获
- [ ] **M1-T3** 通道 C：把 `SyntaxError`/`IndentationError`/`TabError`/`TokenError` 统一归一为 `ParseErrorInfo(kind, lineno, offset, raw_msg, text)`，`kind` 由**结构特征**判定（非 msg 文本）：`fstring_brace`/`bracket`/`indent`/`generic` → 验收：03 → `lineno=11,offset=8`；08 → `kind="fstring_brace", lineno=8, offset=34`
- [ ] **M1-T4** 实现 `engine/brackets.py` `BracketMatcher`：字符级状态机，跳过单/双/三引号字符串、注释、转义符，栈式配对，返回首个未闭合开括号的 `(line, col, expect)` → 验收：`foo(bar(1)` 报 col=4 的 `(`；`if d["k=v"]:` 不报
- [ ] **M1-T5** 实现 `engine/scope.py` `ScopeBuilder`（Visitor）：Module/FunctionDef/AsyncFunctionDef/Lambda/ClassDef/4 种 comprehension 作用域 push-pop；收录 9 类绑定（Assign/AnnAssign/AugAssign/NamedExpr、参数全类型、import+asname、`except as`、`with as`、for 目标、解包、函数/类名、global/nonlocal） → 验收：`test_case_01` 模块作用域含 `orjson`/`List`；`test_case_02` 函数作用域含 `e`
- [ ] **M1-T6** `ScopeBuilder` 补动态特性降级：作用域内出现 `exec`/`eval`/`globals()`/`locals()`/`import *` 时标 `unresolvable=True` → 验收：含 `exec` 的样例不产生 undefined 报告
- [ ] **M1-T7** 实现 `ScopeTable` 查询：`resolve(name, scope)` 沿链上溯并**跳过 class 作用域**，最外层落 `set(dir(builtins))` + 模块魔术名（`__file__`/`__name__`/`__all__`/`__doc__`） → 验收：`print`/`len`/`sum`/`round`/`set`/`open` 均解析成功
- [ ] **M1-T8** `ScopeTable` 读写标记：每个绑定带 `read: bool`，`resolve` 命中时置位，供 unused-variable 复用 → 验收：`test_case_04` 中 `result` 已读、`temp_value`/`final_count` 未读
- [ ] **M1-T9** 实现 `rules/base.py`：`Rule` 抽象基类 + `AstRule(ast.NodeVisitor)` + `TokenRule` + `ParseFailureRule` + `ScenarioChecker`；`AstRule.report(node, ...)` 为**唯一行号出口**（列基准归一 0→1-based） → 验收：任何规则实现内不出现行号算术
- [ ] **M1-T10** 实现 `engine/registry.py`：`@register` 规则注册表 + `@register_checker` checker 注册表，import 时自动填充 → 验收：`--list-rules` 能列出已注册规则名
- [ ] **M1-T11** 实现 `engine/orchestrator.py`：文件发现（单文件/目录递归/stdin）→ 构建 Context → **按 parse_status 分支调度**（ok 走 AstRule+TokenRule；syntax_error 走 TokenRule+ParseFailureRule）→ 规则级 try/except 收 `tool_errors` → 去重 → 优先级压制（`assign-in-condition` > `unbalanced-bracket` > `syntax-error`）→ 按 `(line, column, severity)` 排序 → 验收：空规则集下 11 个文件全部产出 0 issue 且不崩
- [ ] **M1-T12** 单测 `tests/test_parser.py` + `test_scope.py`：三通道分支、`BracketMatcher` 6 组、作用域 9 类绑定 → 验收：全绿

**Gate M1**：11 个文件全部走完解析层，`parse_status` 分布为 9 ok / 2 syntax_error；`ScopeTable` 在 `test_case_01`/`test_case_02` 上解析出 0 个未定义名（即探针 4 的 3 个误报源全部消除）。

---

## M2 语法严重错误规则（error 级）

本模块 4 条规则全部 error 级，对应 PRD 红线「error 级 0 漏报」。**这是全项目风险最高的模块**，因为 2 个用例的 AST 完全不可用。

- [ ] **M2-T1** `rules/assign_in_condition.py` — `TokenRule` 实现：扫 `if`/`while`/`elif` NAME token，向后跟踪括号深度，`depth==0` 处遇 `=` 命中，遇 `:` 或 NEWLINE 终止；跳过非 OP token → 验收：TSD 探针 3 的 8 组边界用例全对（3 命中 / 5 不报）
- [ ] **M2-T2** 同规则 `ParseFailureRule` 兜底分支：`tokenize` 也失败时用 `ParseErrorInfo.lineno` 取该行做单行词法判断；**禁止依赖 `raw_msg` 文本** → 验收：注入一个 token 化失败 + 条件误用的构造样例可检出
- [ ] **M2-T3** 锚点校准：报告位置取 `=` token 的 `start`（非 `If` 节点行），列做 0→1-based 归一 → 验收：`test_case_03` 输出 `line=11, column=16`
- [ ] **M2-T4** `rules/unbalanced_bracket.py` — 判据 1：`ParseErrorInfo.kind == "fstring_brace"` 直接产出「缺少闭合的 `}`」 → 验收：`test_case_08` 输出 `line=8`，1 条 error
- [ ] **M2-T5** 同规则判据 2：调用 M1-T4 的 `BracketMatcher`，锚到**开括号**位置，消息按 `expect` 动态生成（`)`/`]`/`}`） → 验收：`foo(bar(1)` 与 `[1, 2` 各报 1 条且行列正确
- [ ] **M2-T6** `rules/syntax_error.py` — 兜底规则：仅当前两条均未命中时产出；`IndentationError`/`TabError` 归此规则但消息区分「缩进错误」；消息附 CPython 原始诊断 → 验收：`def f():\npass` 报缩进错误
- [ ] **M2-T7** `rules/undefined_variable.py` — `AstRule`：遍历 Load 型 `Name`，调 `ScopeTable.resolve`，未命中且作用域非 `unresolvable` 则报 error；锚点为 `Name` 节点 → 验收：`test_case_05` → `tax_rate` @ line=11；`test_case_09` → `unknown_var` @ line=16
- [ ] **M2-T8** 验证优先级压制生效：`test_case_03` 只出 1 条 `assign-in-condition`（不叠 `syntax-error`），`test_case_08` 只出 1 条 `unbalanced-bracket` → 验收：两文件 issue 数各为 1
- [ ] **M2-T9** 单测 `tests/test_rules_error.py`：4 条规则各 3+ 正例 3+ 反例，含探针 3 全部边界 → 验收：全绿
- [ ] **M2-T10** 红线回归测试 `tests/test_redline.py`：断言 4 个 error 全部检出（03/05/08/09）+ 断言 `test_case_01`/`test_case_02` 输出为空列表 → 验收：6 条断言全绿，此文件后续每次提交必跑

**Gate M2**：`test_case_03/05/08/09` 的 4 个 error 级问题 100% 检出，行号为 11/11/8/16；两个正例 0 输出。**PRD 红线 1、2 在此关闭。**

---

## M3 规范与逻辑错误规则（warning / info 级）

- [ ] **M3-T1** `rules/unused_variable.py` — 复用 `ScopeTable` 读写标记，报 `assigned && !read` 的**函数内**绑定；锚点为首个 Store 型 `Name`；排除清单：参数、`_`/`__`* 前缀、global/nonlocal、for 目标、`with as`、`except as`、解包成员、类属性、模块级变量 → 验收：`test_case_04` → 2 条 @ 9,16；`test_case_09` → 1 条 @ 13；`result` 不报
- [ ] **M3-T2** `rules/unused_import.py` — 收集 `Import`/`ImportFrom` 绑定（含 `asname`、`import a.b` 取顶层 `a`），**必须遍历 annotation 节点**（`arg.annotation`/`returns`/`AnnAssign.annotation`）与 `Attribute` 根 Name；`__init__.py` 与 `__all__` 中的名字豁免 → 验收：`test_case_06` → `os`@6+`sys`@7 两条 info，`List` 不报；`test_case_01` 0 条
- [ ] **M3-T3** `unused_import` 补检出标答遗漏项：`test_case_09` → `math`@8 + `random`@9 共 2 条，`math` 那条标 `baseline_gap=true` → 验收：该文件 unused-import 为 2 条（PRD 裁定 4）
- [ ] **M3-T4** `rules/bare_except.py` — `visit_ExceptHandler`，`node.type is None` 命中，必须调 `generic_visit` 以覆盖嵌套 try → 验收：`test_case_07` → 1 条 @ 12；`test_case_02` 的 `except AttributeError as e` 不报
- [ ] **M3-T5** `rules/prefer_orjson.py` — `visit_Import`（`import json`）+ `visit_ImportFrom`（`from json import ...`）+ `visit_Call`（`Call→Attribute→Name` 结构匹配，带别名跟踪集）；锚点用 `Attribute` → 验收：`test_case_11` → 3 条 @ 6,11,16
- [ ] **M3-T6** `prefer_orjson` 的 `suggestion` 差异化：`dumps` 提示返回 `bytes` 需 `.decode()` 且 `ensure_ascii` 不支持（第 16 行正是该场景）；`loads` 提示直接替换 → 验收：第 16 行 suggestion 含 bytes 与 ensure_ascii 说明
- [ ] **M3-T7** `rules/scenario/naming_prefix.py` — `@register_checker("function_name_prefix")`：关键词命中 + docstring 语义辅助判据（含「批改/评分/得分/打分」）+ `required_prefixes` + `exempt_prefixes` + 词根豁免（名字已含 score/grade） → 验收：`calculate_result`@9 命中，`grade_submission`@16 豁免，`test_case_01` 的 `calculate_score` 豁免
- [ ] **M3-T8** `rules/scenario/require_try_except.py` — `@register_checker("function_requires_try")`，默认 `enabled: false`，作为「场景可扩展」的第二个 checker 示例 → 验收：手动开启后可在无 try 的 `score_*` 函数上命中
- [ ] **M3-T9** `rules/scenario_rule.py` — `ScenarioRule(AstRule)`：从配置动态实例化 checker 列表，单遍遍历 AST，在 `visit_FunctionDef`/`visit_AsyncFunctionDef`/`visit_ClassDef` 挂载点依次委托；统一冠 `rule="scenario-rule"`，子规则 id 写入 `sub_rule` → 验收：`--scenario general` → `test_case_10` 0 条；`--scenario grading` → 1 条 warning @ 9
- [ ] **M3-T10** 新场景零代码验证：新增 `config/scenarios/data_cleaning.yaml`（复用 `function_name_prefix` checker，关键词 clean/wash/filter，前缀 `clean_`/`preprocess_`），不改任何 `.py` → 验收：`--scenario data_cleaning` 可运行并在构造样例上命中
- [ ] **M3-T11** 5 条扩展规则 `rules/extended/`：`mutable-default-arg`（`args.defaults` 含 List/Dict/Set/Call-to-set）、`except-pass`（handler body 仅 Pass）、`unreachable-code`（Return/Raise/Continue 之后同级语句）、`f-string-missing-prefix`（Constant str 含 `{name}` 且非 JoinedStr）、`hardcoded-model-param`（Call 的 kwargs 中 temperature/max_tokens 为字面量） → 验收：每条各 1 正 1 反用例通过，且**全部在 `test_case_01`/`test_case_02` 上 0 输出**
- [ ] **M3-T12** 单测 `tests/test_rules_norm.py` + `test_scenario.py`：逐规则正反用例 + 场景切换双向断言 → 验收：全绿
- [ ] **M3-T13** 全量回归：重跑 M2-T10 红线测试，确认新增 9 条规则未破坏正例 0 误报 → 验收：红线测试仍全绿

**Gate M3**：通用场景全测试集输出 **15 条**（error 4 / warning 7 / info 4）；批改场景 `test_case_10` 额外 1 条；正例仍 0 条。

---

## M4 CLI 入口与结构化报告（JSON）

- [ ] **M4-T1** `cli.py` argparse：位置参数 `targets`（多值，文件/目录）+ `--stdin` + `--scenario` + `--config` + `--format {json,markdown,html,console}` + `--output` + `--output-dir` + `--recursive` + `--fail-on {error,warning,info,never}` + `--verbose` + `--list-rules` + `--version` → 验收：`--help` 输出完整，各参数可组合
- [ ] **M4-T2** 输入形态三通路：单文件、目录递归（glob `**/*.py`，跳过非 `.py` 并记日志）、stdin（`--stdin` 读全量文本，虚拟 path `<stdin>`）；UTF-8 + BOM 容错 → 验收：三种方式评审 `test_case_09` 结果一致
- [ ] **M4-T3** `reporters/json_reporter.py` — 按 TSD 第 4 节 schema 输出：`schema_version/tool/generated_at/scenario/target{path,language,total_lines,sha256,parse_status}/summary{total,by_severity,by_rule}/issues[]/tool_errors[]`；`ensure_ascii=False`、`indent=2`、键序稳定 → 验收：输出可被 `json.load` 解析，中文不转义
- [ ] **M4-T4** `Issue` 五项硬字段校验：`line/severity/rule/message/suggestion` 缺任一则构造期抛错 → 验收：单测断言缺字段报错
- [ ] **M4-T5** `reporters/console_reporter.py` — 终端摘要：`path:line:col severity rule message`（可点击格式）+ 尾部分级统计；Windows 终端色彩降级处理 → 验收：11 个文件跑通显示正常
- [ ] **M4-T6** 批量汇总：`--output-dir` 下每文件一份 `<name>_result.json` + 一份 `summary.json`（`files[]` 含各级计数与报告路径、全局 `by_severity`/`by_rule`、`failed_files`） → 验收：一条命令产出 12 个 JSON
- [ ] **M4-T7** 退出码：无 error → 0；有 error（或达 `--fail-on` 阈值）→ 1；工具自身异常 → 2 + traceback 入日志 → 验收：`test_case_01` 返回 0，`test_case_03` 返回 1
- [ ] **M4-T8** 异常隔离三层收口：规则级（→`tool_errors`）、文件级（→`failed_files`，批量继续）、进程级（顶层兜底）；构造一个故意抛异常的规则验证前两层 → 验收：注入异常后其余规则与文件仍正常完成
- [ ] **M4-T9** `tools/run_testsuite.py` — 一条命令跑完 11 个文件（general 场景）+ `test_case_10` 的 grading 场景，全部结果落 `results/` → 验收：单命令产出全套结果，无崩溃，耗时 < 5s
- [ ] **M4-T10** `tools/compare_baseline.py` — 四级匹配（L1 `(rule,symbol)` / L2 `(rule,line±0)` / L3 `(rule,line±2)` / L4 规则文件内唯一）；`symbol` 从标答 message 的反引号正则提取；产出 `comparison_report.json` + `line_drift.md` + `metrics.json` → 验收：漏报数 = 0，行号漂移表与 TSD 4.4 那 5 条一致
- [ ] **M4-T11** 生成 `expected_results.corrected.json`：5 条行号校正 + 补 `test_case_09:8` 的 `math`，总数 15 → 验收：工具输出对修正版标答 100% 匹配
- [ ] **M4-T12** `--list-rules` 输出当前场景生效规则表（规则名/类别/severity/enabled） → 验收：general 下 `scenario-rule` 显示 disabled，grading 下 enabled
- [ ] **M4-T13** 单测 `tests/test_cli.py` + `test_json_report.py`：参数组合、退出码、schema 字段完整性、stdin 通路 → 验收：全绿
- [ ] **M4-T14** 集成快照测试 `tests/test_integration.py`：11 个文件完整输出与修正版标答逐条断言 → 验收：15 条 issue 全匹配

**Gate M4**：`python tools/run_testsuite.py` 一条命令产出全套 JSON；`python tools/compare_baseline.py` 报告 **error 级漏报 0**、总误报 0（`math` 那条标 `baseline_gap` 不计误报）。**PRD 红线 3、4、5 在此关闭。**

---

## M5 交付物补齐（非核心链路，作业提交必需）

- [ ] **M5-T1** `reporters/markdown_reporter.py` — 汇总表 + 按文件分组的问题明细 + 代码片段引用
- [ ] **M5-T2** `reporters/html_reporter.py` — 单文件自包含（内联 CSS），严重程度色彩标识、按规则/文件双向筛选（加分项）
- [ ] **M5-T3** `reporters/lark_uploader.py` — Lark CLI（i讯飞版）上传 Markdown，可插拔；凭证缺失/认证失败 → 降级本地输出 + 提示手动路径，**不阻断主流程**
- [ ] **M5-T4** `README.md` — 安装、依赖清单、CLI 全参数、14 条规则说明表、**「新增一条规则」与「新增一个场景」两个完整示例**
- [ ] **M5-T5** 《AI 提效实践报告》：架构与技术选型、规则与 AST 检查逻辑、结构化输出设计、Claude Code 协作过程与关键提示词（含 PRD→TSD→WBS 三份文档的生成过程）、五组探针实验记录、运行截图、行号漂移与标答遗漏的证据说明、提效前后对比
- [ ] **M5-T6** 演示录屏：正例 0 报告 → 反例检出 → 语法错误降级通道 → 场景切换双向对比 → 批量评审 + 比对报告
- [ ] **M5-T7** 云文档上传并开放查看权限，回填链接

**Gate M5**：README 可让他人零沟通跑通；实践报告六项内容齐全；录屏覆盖场景切换与降级通道两个技术亮点。

---

## 关键路径与风险

```
M0 ──> M1 ──> M2 ──> M3 ──> M4 ──> M5
        │       └─ 风险最高：2 个用例 AST 不可用，靠三通道降级
        └─ 风险次高：作用域表少收一类绑定 = 正例误报 = 红线失守
```

| 风险 | 触发条件 | 缓解 |
|---|---|---|
| error 漏报 | 只做 AST 单通道 | M1-T3 三通道 + M2-T10 红线测试每次必跑 |
| 正例误报 | 作用域表漏收 import/`except as`/参数 | M1-T5/T7 逐类落地，Gate M1 专项验证 |
| 跨版本失效 | 依赖 `SyntaxError.msg` 文本 | M2-T2 明确禁止，改用结构特征判定 |
| 扩展规则伤正例 | M3-T11 新增 5 条规则 | M3-T13 全量回归红线测试 |

每个模块完成后跑 `pytest tests/test_redline.py`，这是唯一不可退让的门槛。
