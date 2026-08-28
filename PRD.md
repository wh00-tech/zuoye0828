# 面向特定场景的代码评审工具 · 产品需求文档（PRD）

| 项 | 内容 |
|---|---|
| 文档版本 | v1.0（待评审确认） |
| 日期 | 2026-08-27 |
| 关联作业 | 2026 校招-教育群 AI 提效-代码评审工具研发小作业 |
| 事实来源 | `作业.md`、`code_review_testcases/expected_results.json`、`code_review_testcases/README.md`、11 个测试文件 |
| 状态 | 待用户确认后进入技术设计与实现 |

---

## 1. 背景与要解决的问题

研究、研发、测试同事在数据清洗、训练迭代、引擎/平台研发、测试工具研发中大量编写代码。AI 编程工具提升了产出速度，但**不保证质量**：大模型参数配置不规范、组件版本不匹配、条件判断误用赋值、变量声明未使用等问题，往往到测试甚至生产环境才暴露，修复成本高。

当前评审高度依赖个人经验，存在三个痛点：

- **效率低**：人工逐行看，无法规模化
- **覆盖不全**：靠记忆，容易漏
- **标准不统一**：不同人、不同场景尺度不一致

本工具的定位：**把质量卡控左移到编码阶段**，用静态分析在提交前自动拦截低级错误与规范问题，并支持按业务场景叠加专属规则集，使规则可沉淀、可共享、可从个人扩展到小组/群层面。

---

## 2. 核心目标

### 2.1 一句话定义

一个基于 Python AST 的命令行静态代码评审工具，输入一段代码或一个/一批 Python 文件，输出带行号、严重程度、规则名、问题描述和修复建议的结构化评审报告。

### 2.2 输入形态

| 输入方式 | 形式 | 说明 |
|---|---|---|
| 单文件 | `code-review path/to/file.py` | 主用法 |
| 目录/批量 | `code-review ./src --recursive` | 遍历 `*.py`，逐文件评审 + 汇总 |
| 标准输入 | `cat a.py \| code-review --stdin` | 支持"一段代码"直接评审 |
| 场景选择 | `--scenario general \| grading` | 决定叠加哪套场景规则集 |
| 规则配置 | `--config rules.yaml` | 覆盖默认规则配置 |

约束：仅支持 UTF-8 编码的 Python 源码（≥ Python 3.8 语法）。非 Python 文件跳过并记录。

### 2.3 输出形态

| 输出 | 目标 | 说明 |
|---|---|---|
| **JSON 报告**（主）| `--output report.json` | 机器可读，唯一权威结构，用于与标准答案自动比对 |
| 终端摘要 | stdout | 人可读，带颜色和 `文件:行:列` 可点击定位 |
| Markdown 报告 | `--format markdown` | 用于粘贴进实践报告、云文档 |
| HTML 报告 | `--format html` | 加分项，单文件自包含 |
| 批量汇总 | `--output-dir results/` | 每文件一份 JSON + 一份 `summary.json` |
| i 讯飞云文档 | `--upload` | 通过 Lark CLI（i讯飞版）上传 Markdown 报告 |
| 退出码 | `0/1/2` | 0 = 无 error 级问题；1 = 存在 error（可用 `--fail-on` 调整阈值）；2 = 工具自身异常 |

### 2.4 端到端链路

```
代码导入 → 语法解析（ast + tokenize，解析失败走降级通道）
        → 规则检查（配置驱动，逐规则独立执行）
        → 问题定位与分级（行/列 + severity）
        → 结构化报告输出（JSON / MD / HTML / 云文档）
```

---

## 3. 功能范围

### 3.1 基线规则集

作业规则表列出 8 条规则，但测试集标准答案中实际出现了 **第 9 条规则名 `unbalanced-bracket`**（`test_case_08`）。作业表把"括号不匹配"描述在语法严重错误类别下，标答却将其作为独立规则名输出。

**裁定（已确认）：实现 9 条基线规则**，`unbalanced-bracket` 独立成规则，`syntax-error` 作为兜底。若只实现 8 条并把括号不匹配报成 `syntax-error`，与标答比对时会被判为 `unbalanced-bracket` 漏报（error 级），直接触碰评分红线。规则数量上限开放，可在 9 条之上继续扩展（见 3.6 扩展规则）。

| # | 规则名 | 类别 | severity | 触发条件 | 输出信息示例 |
|---|---|---|---|---|---|
| 1 | `assign-in-condition` | 语法严重错误 | **error** | `if`/`while`/`elif` 条件中使用 `=` 而非 `==` | 第 N 行：条件判断中疑似误用赋值运算符 `=`，应为 `==` |
| 2 | `unbalanced-bracket` | 语法严重错误 | **error** | `()` `[]` `{}` 或 f-string 占位符括号不匹配/缺少闭合 | 第 N 行：括号不匹配，缺少闭合的 `}` |
| 3 | `syntax-error` | 语法严重错误 | **error** | AST 解析失败且不属于上述两类的其他严重语法错误（含缩进错误） | 第 N 行：语法错误，无法解析 |
| 4 | `undefined-variable` | 逻辑 | **error** | 引用了当前作用域链与内建命名空间中均未定义的变量 | 第 N 行：引用了未定义的变量 `y` |
| 5 | `unused-variable` | 规范 | warning | 局部变量声明/赋值后在其作用域内从未被读取 | 第 N 行：变量 `x` 声明后未被使用 |
| 6 | `bare-except` | 规范 | warning | 使用裸 `except:` 未指定异常类型 | 第 N 行：建议指定捕获的异常类型 |
| 7 | `prefer-orjson` | 性能 | warning | `import json`、`json.loads`、`json.dumps` 等标准库 json 用法 | 第 N 行：建议使用高性能的 orjson 替代标准库 json |
| 8 | `unused-import` | 规范 | info | 导入的模块/符号在文件内未被使用（含类型注解中的使用） | 第 N 行：导入的 `os` 未被使用 |
| 9 | `scenario-rule` | 特定场景 | warning | 违反当前场景规则集中的约定（命名前缀、必须异常处理等） | 第 N 行：批改场景下，评分相关函数应以 `score_` 或 `grade_` 开头 |

**severity 语义定义**

- `error`：会导致运行异常或明确的逻辑错误，**必须修复**，影响退出码
- `warning`：不影响运行但违反规范或有性能/健壮性隐患，**应修复**
- `info`：提示性，冗余代码或可优化点，**建议修复**

**规则去重与优先级**：同一位置命中多条规则时，按 `assign-in-condition` > `unbalanced-bracket` > `syntax-error` 的优先级只报最具体的一条，避免一个语法错误被重复报成两三条（同时也防止在正例上叠加误报）。

### 3.2 场景规则机制

必须体现"按场景加载不同规则集"，而非硬编码：

- 通用场景 `general`：仅启用规则 1–8
- 批改场景 `grading`：在通用规则基础上叠加 `scenario-rule` 子规则集
  - `grading/naming-prefix`：评分相关函数须以 `score_` / `grade_` 开头（关键词、前缀白名单均可配）
  - 预留 `grading/require-try-except`（评分入口函数须含异常处理）作为扩展示例
- 场景定义存放在独立配置文件（如 `scenarios/grading.yaml`），**新增场景只需加配置文件，不改核心代码**
- 同一文件在不同场景下检出结果不同 —— 这是验收要点（`test_case_10`）

### 3.6 扩展规则（在 9 条基线之上，加分项）

同一插件机制下追加，默认 `enabled: true`，但**任何扩展规则不得在 `test_case_01` / `test_case_02` 上产生输出**：

| 规则名 | 类别 | severity | 触发条件 |
|---|---|---|---|
| `mutable-default-arg` | 逻辑 | warning | 函数默认参数使用 `[]` / `{}` / `set()` 等可变对象 |
| `except-pass` | 规范 | warning | `except` 块内仅 `pass`，异常被静默吞掉 |
| `unreachable-code` | 逻辑 | warning | `return` / `raise` / `continue` 之后的同级语句 |
| `f-string-missing-prefix` | 规范 | info | 字符串含 `{var}` 占位但缺少 `f` 前缀 |
| `hardcoded-model-param` | 特定场景 | info | 大模型调用中 `temperature` / `max_tokens` 等硬编码字面量（呼应背景中"大模型参数配置不规范"） |

### 3.3 规则配置化

- 配置格式：YAML（兼容 JSON），含全局默认 `rules.yaml` + 场景覆盖 + CLI 参数三级合并，优先级 CLI > 场景 > 全局
- 每条规则可配：`enabled`（开/关）、`severity`（可覆盖默认级别）、`options`（规则专属参数，如 orjson 的模块白名单、命名前缀列表）、`exclude`（文件/路径排除）
- 规则以插件方式注册（统一 `Rule` 接口 + 注册表），**新增规则 = 新增一个规则类 + 一段配置**，不修改调度核心
- 支持 `--list-rules` 查看当前生效规则及其级别

### 3.4 日志、异常处理与结果保存

- 分级日志（DEBUG/INFO/WARNING/ERROR），`--verbose` 输出到终端，同时写入 `logs/review.log`
- **单条规则抛异常不得中断整体评审**：捕获并降级为报告内 `tool_errors` 条目，其余规则继续执行
- 单文件失败不中断批量任务，汇总中标记该文件状态
- 文件不存在、编码错误、非 Python 文件均给出明确提示而非堆栈崩溃
- 报告落盘为 UTF-8（`ensure_ascii=false`），保证中文可读

### 3.5 i 讯飞云文档上传

- 生成 Markdown 报告后，通过 Lark CLI（i讯飞版）统一认证上传，输出可查看链接
- 设计为**可插拔 exporter**：凭证缺失或认证失败时，不阻断评审主流程，降级为本地文件输出并提示手动上传路径
- 依赖外部认证环境，此项按"能力就绪 + 有演示证据"验收

---

## 4. JSON 报告结构（验收核心）

单文件报告：

```json
{
  "schema_version": "1.0",
  "tool": { "name": "code-reviewer", "version": "0.1.0" },
  "generated_at": "2026-08-27T16:45:00+08:00",
  "scenario": "general",
  "target": {
    "path": "code_review_testcases/test_case_09_multiple_issues.py",
    "language": "python",
    "total_lines": 21,
    "sha256": "…",
    "parse_status": "ok"
  },
  "summary": {
    "total": 4,
    "by_severity": { "error": 1, "warning": 1, "info": 2 },
    "by_rule": { "undefined-variable": 1, "unused-variable": 1, "unused-import": 2 }
  },
  "issues": [
    {
      "rule": "undefined-variable",
      "category": "逻辑",
      "severity": "error",
      "line": 16,
      "column": 20,
      "end_line": 16,
      "end_column": 31,
      "symbol": "unknown_var",
      "message": "引用了未定义的变量 `unknown_var`",
      "suggestion": "请检查变量名拼写，或在使用前完成赋值/作为函数参数传入",
      "snippet": "    result = x * y + unknown_var",
      "detector": "ast",
      "confidence": "high"
    }
  ],
  "tool_errors": []
}
```

批量汇总 `summary.json` 额外包含：`files` 数组（每文件路径 + 各级别计数 + 报告路径）、全局 `by_severity` / `by_rule` 统计、`failed_files`。

字段硬性要求：每个 issue **必须**同时具备 `line`、`severity`、`rule`、`message`、`suggestion` 五项（对应作业"对每个问题给出：所在行号、严重程度、规则名称、问题描述和修复建议"）。

---

## 5. 技术方案要点（约束性）

以下不是完整设计，是 PRD 层面必须锁定的技术约束：

1. **必须基于 AST 或等价静态分析**，禁止仅用字符串匹配（评分硬约束：仅字符串匹配则"代码工程质量"不得超过及格档）。主通道为 `ast` 模块的节点遍历 + 作用域符号表分析。
2. **必须有解析失败降级通道**。`test_case_03`（`if user_id = 100:`）和 `test_case_08`（f-string 缺 `}`）都是**真语法错误，`ast.parse` 会直接抛 `SyntaxError`**，AST 通道拿不到任何节点。降级方案：用 `tokenize`/词法级括号配对栈 + `SyntaxError` 的行列信息做定位判定，仍属静态词法分析而非朴素字符串匹配。这两条是 error 级红线用例，降级通道的正确性直接决定"检查准确性"能否评优。
3. **`undefined-variable` 必须做完整作用域分析**：模块/函数/类/推导式作用域链、`global`/`nonlocal`、函数参数、`for` 循环变量、`with as`、`except as`、Python 内建命名空间（`sum`/`len`/`print`/`open`/`set`/`round` 等），否则会在两个正例上大量误报。
4. **`unused-import` 必须检查类型注解中的使用**：`test_case_06` 的 `from typing import List` 仅用于返回值注解 `-> List[str]`，若不遍历 annotation 节点会误报 info。
5. **`unused-variable` 只报可确定的局部变量**：排除函数参数、`_`、`__all__` 等约定名、被 `global`/`nonlocal` 声明的名字、增强赋值与解包中的部分绑定，宁可少报也不在正例上误报。

---

## 6. 验收标准

### 6.1 红线（必须满足，任一不满足即视为未通过）

1. **error 级 0 漏报**。测试集通用场景下共 4 个 error 级问题，必须全部检出：

| 用例 | 规则 | 标答行号 | 文件实际行号 |
|---|---|---|---|
| `test_case_03` | `assign-in-condition` | 9 | 11 |
| `test_case_05` | `undefined-variable` | 10 | 11 |
| `test_case_08` | `unbalanced-bracket` | 8 | 8 |
| `test_case_09` | `undefined-variable` | 16 | 16 |

2. **两个正例 0 误报**：`test_case_01`、`test_case_02` 在通用场景下必须输出空 `issues`。
3. **结构化 JSON 输出可用**：符合第 4 节 schema，可被脚本解析并与 `expected_results.json` 自动比对。
4. **场景切换生效**：`test_case_10` 在 `--scenario general` 下 0 问题，在 `--scenario grading` 下检出 1 条 `scenario-rule` warning。
5. **AST 驱动**：核心检查逻辑基于 AST/词法分析，代码中无以正则匹配代替语法分析的规则实现。

### 6.2 量化目标

| 指标 | 目标 |
|---|---|
| error 级漏报数 | **0** |
| 总误报数（相对标答逐条枚举） | ≤ 2，且仅限 info/warning 级 |
| 行号精度 | 与源码真实位置完全一致（不是与标答一致，见 6.4） |
| 全测试集运行 | 一条命令跑完 11 个文件，全部产出 JSON，无崩溃 |
| 单文件评审耗时 | < 1s（百行量级） |
| 9 条规则覆盖 | 每条规则至少在一个用例上被正确触发 |

### 6.3 测试集期望值（以 `expected_results.json` 逐条枚举为唯一口径）

逐条统计后的真实数字：**通用场景 14 条**（error 4 / warning 7 / info 3），批改场景额外 1 条 warning，合计 15 条。

> 材料中三处统计口径互相矛盾：`作业.md` 称"总预期问题数 14 个（error 4 / warning 5 / info 4）"，`README.md` 称"总预期问题数 16（error 4 / warning 8 / info 4）"，而标答 JSON 逐条枚举为 error 4 / warning 7 / info 3 = 14。**裁定（已确认）：以工具实测 + 标答 JSON 逐条枚举为准**，忽略两处文字统计，因为比对脚本读的是 JSON。加上 6.5 节补充的 `import math`，工具在通用场景下的正确输出为 **15 条**（error 4 / warning 7 / info 4）。

| 文件 | 通用场景期望 |
|---|---|
| 01_correct | 0 |
| 02_correct | 0 |
| 03_assign_in_condition | 1 error |
| 04_unused_variable | 2 warning |
| 05_undefined_variable | 1 error |
| 06_unused_import | 2 info |
| 07_bare_except | 1 warning |
| 08_unbalanced_bracket | 1 error |
| 09_multiple_issues | 1 error + 1 warning + 1 info |
| 10_scenario_rule | 0（批改场景 1 warning） |
| 11_prefer_orjson | 3 warning |

### 6.4 比对方式（重要）

**标答行号存在最多 +2 行的系统性漂移**，超出 README 声明的 ±1 容差。实测对照：

| 用例 | 标答行号 | 实际行号 | 偏移 |
|---|---|---|---|
| 03 | 9 | 11 | +2 |
| 04 | 8, 15 | 9, 16 | +1 |
| 05 | 10 | 11 | +1 |
| 07 | 10 | 12 | +2 |
| 09 | 7, 11, 16 | 9, 13, 16 | +2, +2, 0 |
| 10 | 7 | 9 | +2 |
| 06 / 08 / 11 | 6,7 / 8 / 6,11,16 | 一致 | 0 |

原因是测试文件的头部 docstring 后来被加长，标答行号未同步更新（标答 README 自己也注明"若测试文件被修改，需同步更新标准答案"）。

**裁定（已确认）**：工具输出**源码真实行号**，不迁就标答。比对脚本采用「规则名 + 符号名」优先匹配、行号容差放宽到 ±2 的策略，并在比对报告中单独列出"标答行号漂移"清单作为证据。这条要在实践报告里写明，避免评委按 ±1 判为行号不准。

### 6.5 标答遗漏项 —— 必须补充检出

`test_case_09` 第 8 行 `import math` 实际也**从未被使用**（已用 AST 原型验证：该文件 unused import 为 `math`@8 与 `random`@9 两个），但标答只列了 `import random`。

**裁定（已确认）：这是标答遗漏，工具必须补充检出这一条**，不做抑制、不加开关。因此：

- 工具在 `test_case_09` 上的正确输出是 **4 条**（1 error + 1 warning + 2 info），而非标答的 3 条
- 全测试集通用场景正确输出为 **15 条**，标答为 14 条，差异项即此条
- 交付物中额外提供 `expected_results.corrected.json`（修正版标答：补齐该条 + 修正 6.4 节的行号漂移），与原标答并列提交，比对报告同时给出「对原标答」和「对修正标答」两组数字
- 该条在报告中标注 `"baseline_gap": true`，明确它是标答遗漏而非工具误报，避免被计入误报数

### 6.6 交付物清单

- 可运行源码（含 `rules.yaml`、`scenarios/*.yaml`）
- README：安装、依赖清单、CLI 用法、规则说明、扩展新规则指引
- 11 个测试文件的完整 JSON 评审结果 + `summary.json` + 与标答的比对报告
- 《AI 提效实践报告》：架构与技术选型、规则与 AST 检查逻辑、结构化输出设计、Claude Code 协作过程与关键提示词、运行截图、演示录屏、提效前后对比
- 云文档链接（开放查看权限）

---

## 7. 范围外（本期不做）

- 多语言支持（JS/Java 等）—— 架构上预留语言适配层，本期只实现 Python，作为加分项方向
- 自动修复（auto-fix）/ IDE 插件 / CI 集成
- 跨文件、跨模块的调用链与类型推断分析（`undefined-variable` 仅做单文件作用域分析）
- 基于大模型的语义级评审 Agent —— 列为扩展加分项，非本期基线

---

## 8. 里程碑

| 阶段 | 产出 | 验收点 |
|---|---|---|
| M1 骨架 | CLI + 配置加载 + AST 解析 + JSON 输出 | 能跑通空规则集并产出合规 JSON |
| M2 error 级规则 | 规则 1–4 + 解析失败降级通道 | `test_case_03/05/08/09` 全部检出，正例 0 误报 |
| M3 规范/性能规则 | 规则 5–8 | 04/06/07/11 结果与标答一致 |
| M4 场景机制 | `scenario-rule` + 场景配置 | `test_case_10` 双场景表现正确 |
| M5 工程化 | 日志、异常兜底、Markdown/HTML 报告、批量汇总、比对脚本 | 一条命令跑完全集并产出比对报告 |
| M6 交付 | 云文档上传、实践报告、录屏 | 提交物齐全 |

---

## 9. 裁定记录与剩余待确认

已确认的四项裁定（2026-08-27）：

| # | 事项 | 裁定 |
|---|---|---|
| 1 | 规则数量 | 实现 9 条基线规则，上限开放，可继续扩展（见 3.6） |
| 2 | 行号策略 | 输出源码真实行号，比对时容差 ±2 并附漂移清单 |
| 3 | 统计口径 | 以工具实测 + 标答 JSON 逐条枚举为准，忽略两处文字统计 |
| 4 | 标答遗漏 | 补充检出 `test_case_09:8` 的 `import math`，并提供修正版标答 |

剩余待确认：

1. **批改场景关键词范围**：`test_case_01` 的 `calculate_score` 在批改场景下也会命中命名前缀规则。默认方案是场景规则的触发关键词与前缀白名单全部走配置，且评测时按测试集 README 只对 `test_case_10` 做场景切换。
2. **云文档上传**：是否已具备 Lark CLI（i讯飞版）认证凭证；若暂不可用，先实现 exporter 接口 + 本地降级，后续补演示。
