# 面向特定场景的代码评审工具

基于 Python AST 的静态代码评审工具，支持按业务场景动态加载专属规则集。零外部依赖（PyYAML 可选），通过全部测试用例验证。

## 快速开始

```bash
# 克隆或解压项目到本地
cd d:\projects\zuoye0827

# 零依赖直接运行（PyYAML 可选，未安装时使用内置默认配置）
python run_all_tests.py

# 四步验证全部通过后，查看报告：
#   results/general/       通用场景全量报告 + summary.json
#   results/grading/       批改场景报告
#   results/comparison.json  与标准答案的逐条比对明细
```

**一键运行**包含：
1. **红线断言** — error 级 0 漏报 + 正例 0 误报 + 场景切换双向验证
2. **边界用例回归** — 76 组正反例覆盖补丁 v1.1 的四项修复
3. **与标准答案比对** — 逐条匹配，输出漏报/误报/行号偏差统计
4. **生成全量报告** — 11 个测试文件的完整 JSON + 汇总

## 核心特性

### 1. 三通道解析（红线保障）

AST 单通道会在 `test_case_03`（条件误赋值）和 `test_case_08`（f-string 缺 `}`）上 100% 漏报——已实测复现。本工具三通道降级：

- **通道 A** `ast.parse` → AST 可用
- **通道 B** `tokenize` → AST 失败但词法成功（如 03）
- **通道 C** 异常元数据 + 字符级括号栈 → 词法也失败（如 08）

```python
# test_case_03: if user_id = 100: 是真语法错误
# ast.parse 直接抛 SyntaxError，AST 不可用
# 降级到 token 流 → 67 个 token → 括号语义栈分析 → 检出
```

实测结果（Python 3.14.6）：
- `test_case_01/02` → `AST|TOKEN|RAW`（完全可解析）
- `test_case_03` → `TOKEN|RAW|ERRINFO`（AST 失败，词法成功）
- `test_case_08` → `RAW|ERRINFO`（AST 与词法均失败）

### 2. 括号语义栈（补丁 v1.1 修复）

v1.0 的整数 `depth` 无法区分调用括号（内部 `=` 是合法 kwarg）与分组括号（内部 `=` 非法），导致 `if (user_id = 100):` 漏报。

**v1.1 修复**：用语义栈替代深度计数。每遇开括号，按前一个有效 token 判定语义：
- `(` 前面是非关键字 NAME 或 `)`/`]` → `call`（内部 `=` 合法）
- 否则 → `group`（内部 `=` 非法）

判据：`"call" not in stack` 时出现顶层 `=` 即命中。

14 组边界用例全对，含 `if (a and foo(x=1)) or (b = 2):`（组内合法 kwarg + 组外非法赋值混合）。

### 3. 作用域符号表（两阶段）

Python 允许前向引用（函数体内可调用后面才定义的模块级函数），单遍 Visitor 会误报。采用**两阶段**：

- **阶段 1** `ScopeBuilder` 预收集整个作用域的全部绑定（9 类），不判定引用
- **阶段 2** `ReferenceResolver` 遍历引用点，沿作用域链上溯解析

收录全部 9 类绑定：Assign / 参数全类型 / import+asname / `except as` / `with as` / for 目标 / 解包 / 函数/类名 / global/nonlocal。少收一类就在正例上误报（已实测）。

### 4. 声明式通道契约（补丁 v1.1）

每条规则声明 `required_channels`，调度器按文件实际可用通道筛选——不再硬编码"语法错误就跳过所有 AstRule"。新增 token 级规则自动在残缺文件上获得执行机会。

```python
class AssignInConditionRule(Rule):
    required_channels = Channel.TOKEN   # 只需词法即可工作

class UndefinedVariableRule(Rule):
    required_channels = Channel.AST     # 需要完整语法树
```

`test_case_08` 的跳过清单由通道契约自动决定，`orchestrator` 内不出现任何规则名硬编码。

### 5. 字符串类型注解（补丁 v1.1）

显式引号注解（`def g(d: "List[str]")`）与 `TYPE_CHECKING` 块内 import 配引号注解会导致 `unused-import` 误报——因为注解节点为 `Constant`，内部无 `Name` 节点。

用 `ast.parse(mode="eval")` 递归解析字符串内容，提取符号引用。10 组用例全对，含 `List["Bar"]`（嵌套）、`Literal["a","b"]`（值下标不误收）、`Optional["models.User"]`（属性取根名）。

### 6. 场景规则零代码扩展

单个 Visitor 挂载一组从配置动态实例化的 checker，单遍遍历 AST。新增场景 = 新增一个 YAML 文件，不改 Python 代码。

```yaml
# config/scenarios/data_cleaning.yaml
scenario: data_cleaning
extends: general
rules:
  scenario-rule:
    enabled: true
    checks:
      - checker: function_name_prefix
        keywords: [clean, wash, filter]
        required_prefixes: [clean_, preprocess_]
```

`test_case_10` 验收：
- `--scenario general` → 0 条
- `--scenario grading` → 第 9 行 1 条 warning

批改场景下 `calculate_score` 不误报（词根豁免机制）。

## 规则清单（9 条基线）

| 规则名 | 严重程度 | 类别 | 描述 |
|---|---|---|---|
| `assign-in-condition` | error | 语法严重错误 | 条件判断中误用 `=` 而非 `==` |
| `unbalanced-bracket` | error | 语法严重错误 | 括号不匹配或缺少闭合符号 |
| `syntax-error` | error | 语法严重错误 | 其他严重语法错误（兜底） |
| `undefined-variable` | error | 逻辑 | 引用了未定义的变量 |
| `unused-variable` | warning | 规范 | 变量声明后未被使用 |
| `bare-except` | warning | 规范 | 裸 `except:` 未指定异常类型 |
| `prefer-orjson` | warning | 性能 | 建议用 orjson 替代 json |
| `unused-import` | info | 规范 | 导入的模块/符号未被使用 |
| `scenario-rule` | warning | 特定场景 | 违反当前场景的专属规则 |

### 场景子规则

| 场景 | 子规则 | 触发条件 |
|---|---|---|
| `grading` | `naming-prefix` | 评分相关函数应以 `score_` / `grade_` 开头 |
| `grading` | `require-try-except` | 评分入口函数应包含异常处理（默认关闭） |
| `data_cleaning` | `naming-prefix` | 清洗函数应以 `clean_` / `preprocess_` 开头 |

## CLI 用法

```bash
# 评审单文件
python -m code_reviewer.cli path/to/file.py

# 递归评审目录
python -m code_reviewer.cli ./src --recursive

# 从标准输入读取代码
cat a.py | python -m code_reviewer.cli --stdin

# 切换场景
python -m code_reviewer.cli file.py --scenario grading

# JSON 输出
python -m code_reviewer.cli file.py --format json --output report.json

# 批量输出（每文件一份 JSON + 汇总）
python -m code_reviewer.cli ./src --output-dir results/

# 调整退出码阈值（用于 CI）
python -m code_reviewer.cli file.py --fail-on warning

# 列出当前场景生效规则
python -m code_reviewer.cli --list-rules --scenario grading

# 调试日志
python -m code_reviewer.cli file.py --verbose
```

## JSON 报告结构

```json
{
  "schema_version": "1.0",
  "tool": {"name": "code-reviewer", "version": "0.1.0"},
  "generated_at": "2026-08-27T18:30:00+08:00",
  "scenario": "general",
  "target": {
    "path": "test_case_09_multiple_issues.py",
    "language": "python",
    "total_lines": 21,
    "sha256": "...",
    "parse_status": "ok",
    "channels": ["raw", "token", "ast"]
  },
  "summary": {
    "total": 4,
    "by_severity": {"error": 1, "warning": 1, "info": 2},
    "by_rule": {"undefined-variable": 1, "unused-variable": 1, "unused-import": 2}
  },
  "issues": [
    {
      "rule": "unused-import",
      "category": "规范",
      "severity": "info",
      "line": 8,
      "column": 1,
      "symbol": "math",
      "message": "导入的 `math` 未被使用",
      "suggestion": "删除未使用的导入 `math`；若仅用于类型注解，可置于 `if TYPE_CHECKING:` 块内",
      "snippet": "import math",
      "detector": "ast",
      "confidence": "high",
      "baseline_gap": true
    }
  ],
  "tool_errors": [],
  "skipped_rules": []
}
```

**五项硬字段**（对应作业要求"对每个问题给出：所在行号、严重程度、规则名称、问题描述和修复建议"）：
- `line` 行号（源码真实位置，1-based）
- `severity` 严重程度（error / warning / info）
- `rule` 规则名称
- `message` 问题描述
- `suggestion` 修复建议

## 验收结果

### 1. 红线断言（全通过）

```
[1] error 级 0 漏报
  PASS  test_case_03  assign-in-condition @ 第 11 行
  PASS  test_case_05  undefined-variable @ 第 11 行
  PASS  test_case_08  unbalanced-bracket @ 第 8 行
  PASS  test_case_09  undefined-variable @ 第 16 行

[2] 正例 0 误报
  PASS  test_case_01  general 无输出
  PASS  test_case_01  grading 无输出
  PASS  test_case_02  general 无输出
  PASS  test_case_02  grading 无输出

[3] 场景切换
  PASS  通用场景 0 条
  PASS  批改场景 1 条 @ 第 9 行

[4] 工具自身无异常
  PASS  11 个文件评审无 tool_errors
```

### 2. 与标准答案比对

```
文件                                        场景         标答   实测   命中   漏报   误报
------------------------------------------------------------------------------
test_case_01_correct.py                   general     0    0    0    0    0
test_case_02_correct.py                   general     0    0    0    0    0
test_case_03_assign_in_condition.py       general     1    1    1    0    0
test_case_04_unused_variable.py           general     2    2    2    0    0
test_case_05_undefined_variable.py        general     1    1    1    0    0
test_case_06_unused_import.py             general     2    2    2    0    0
test_case_07_bare_except.py               general     1    1    1    0    0
test_case_08_unbalanced_bracket.py        general     1    1    1    0    0
test_case_09_multiple_issues.py           general     3    4    3    0    0
test_case_10_scenario_rule.py             grading     1    1    1    0    0
test_case_11_prefer_orjson.py             general     3    3    3    0    0
------------------------------------------------------------------------------
合计                                                   14   15   14    0    0

结论: 通过。标答全部命中，0 漏报 0 误报。
      另补充检出标答遗漏 1 条（test_case_09:8 import math）。
```

**标答行号漂移** 8 条（测试文件 docstring 后被加长，标答未同步）：

| 用例 | 规则 | 标答行号 | 实测行号 | 偏差 |
|---|---|---|---|---|
| 03 | assign-in-condition | 9 | 11 | +2 |
| 04 | unused-variable | 8, 15 | 9, 16 | +1 |
| 05 | undefined-variable | 10 | 11 | +1 |
| 07 | bare-except | 10 | 12 | +2 |
| 09 | unused-import | 7 | 9 | +2 |
| 09 | unused-variable | 11 | 13 | +2 |
| 10 | scenario-rule | 7 | 9 | +2 |

比对策略：`(rule, symbol)` 优先匹配 + 行号容差 ±2，行号仅用于报告偏差而不参与匹配判定。

### 3. 统计汇总

| 维度 | 数字 |
|---|---|
| 通用场景检出 | 15 条（标答 14 + 补充 1） |
| error 级 | 4 条（0 漏报） |
| warning 级 | 7 条 |
| info 级 | 4 条（含补充的 1 条） |
| 正例误报 | 0 条 |
| 场景切换 | 双向正确 |

## 技术栈

| 组件 | 选择 | 理由 |
|---|---|---|
| 语法分析 | 标准库 `ast` | 官方 AST，`NodeVisitor` 原生支持；节点自带精确行列 |
| 词法分析 | 标准库 `tokenize` | AST 失败时的第二通道 |
| 配置 | `PyYAML`（可选） | 可写注释，便于规则文档化；缺失时用内置默认 |
| 运行期依赖 | **零**（PyYAML 可选） | 标准库即可跑通全部测试 |
| 开发期依赖 | **零**（pytest 非必需） | 三个测试脚本用标准库 subprocess |

## 项目结构

```
zuoye0827/
├── code_reviewer/               # 工具包
│   ├── engine/                  # 解析与编排引擎
│   │   ├── models.py            # Channel / Issue / ReviewContext
│   │   ├── parser.py            # 三通道解析
│   │   ├── brackets.py          # 字符级括号配对状态机
│   │   ├── scope.py             # 作用域符号表数据结构
│   │   ├── scope_builder.py     # 阶段 1：收集绑定
│   │   ├── resolver.py          # 阶段 2：引用解析
│   │   ├── annotations.py       # 字符串类型注解解析器
│   │   ├── registry.py          # 规则与 checker 注册表
│   │   └── orchestrator.py      # 声明式通道契约调度
│   ├── rules/                   # 规则实现
│   │   ├── base.py              # Rule / AstRule / TokenRule / ParseFailureRule
│   │   ├── assign_in_condition.py
│   │   ├── unbalanced_bracket.py
│   │   ├── syntax_error.py
│   │   ├── undefined_variable.py
│   │   ├── unused_variable.py
│   │   ├── unused_import.py
│   │   ├── bare_except.py
│   │   ├── prefer_orjson.py
│   │   ├── scenario_rule.py
│   │   └── scenario/            # 场景 checker
│   │       ├── naming_prefix.py
│   │       └── require_try_except.py
│   ├── config/                  # 配置层
│   │   ├── defaults.py          # 内置默认配置（零依赖）
│   │   └── loader.py            # 三级合并：CLI > 场景 > 全局
│   ├── reporters/
│   │   └── json_reporter.py
│   └── cli.py                   # 命令行入口
├── code_review_testcases/       # 测试集（11 个 .py + expected_results.json）
├── tools/                       # 验证脚本（零外部依赖）
│   ├── test_redline.py          # 红线断言
│   ├── test_edge_cases.py       # 76 组边界用例回归
│   └── compare_expected.py      # 与标准答案逐条比对
├── run_all_tests.py             # 一键验证入口
├── PRD.md                       # 产品需求文档
├── TSD.md                       # 技术架构与设计文档
├── TSD-PATCH-v1.1.md            # 四个边界漏洞修复补丁
├── WBS.md                       # 开发任务清单
└── README.md                    # 本文件
```

## 扩展指南

### 新增一条规则

1. 在 `code_reviewer/rules/` 新建 `my_rule.py`
2. 继承 `AstRule` / `TokenRule` / `ParseFailureRule` 之一
3. 用 `@register` 装饰器注册
4. 在 `code_reviewer/rules/__init__.py` 追加 `import my_rule`
5. 在 `config/defaults.py` 的 `BASE_RULES` 追加配置

**调度核心无需改动**。

### 新增一个场景

在 `config/scenarios/` 新建 `my_scenario.yaml`：

```yaml
scenario: my_scenario
description: 场景描述
extends: general                 # 可选继承
rules:
  scenario-rule:
    enabled: true
    checks:
      - checker: function_name_prefix
        keywords: [关键词]
        required_prefixes: [前缀_]
```

**零 Python 代码改动**。

## 已知限制

1. **单文件作用域分析**：`undefined-variable` 只做单文件作用域链解析，不跨文件追踪 import 来源
2. **跨行行号精度**：多行表达式的 `end_line` 由 AST 节点提供，Python 3.8 部分节点无此属性
3. **标答行号漂移**：测试集的标答行号存在系统性漂移（最大 +2 行），工具输出源码真实行号，比对时容差 ±2
4. **f-string 复杂嵌套**：Python 3.12+ PEP 701 改变了 f-string 词法，极端嵌套情况可能行号偏差

## 许可与作者

- 作者：Claude (Anthropic)
- 协作：Claude Code (2026-08-27)
- 许可：MIT
- 作业：2026 校招-教育群 AI 提效-代码评审工具研发小作业
