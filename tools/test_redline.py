"""红线断言：error 级 0 漏报 + 正例 0 误报。

这是评分的关键卡口（作业要求：error 级漏报则"检查准确性"不得评为优）。
每次提交必跑。退出码非 0 即视为不可交付。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from code_reviewer import rules  # noqa: F401,E402
from code_reviewer.config.loader import load_config  # noqa: E402
from code_reviewer.engine import orchestrator  # noqa: E402

CASES = "code_review_testcases"

# (文件, 规则, 期望行号) —— 行号为源码真实位置，非标答漂移值
REDLINE_ERRORS = [
    ("test_case_03_assign_in_condition.py", "assign-in-condition", 11),
    ("test_case_05_undefined_variable.py", "undefined-variable", 11),
    ("test_case_08_unbalanced_bracket.py", "unbalanced-bracket", 8),
    ("test_case_09_multiple_issues.py", "undefined-variable", 16),
]

CLEAN_CASES = ["test_case_01_correct.py", "test_case_02_correct.py"]


def review(filename: str, scenario: str = "general"):
    config = load_config(scenario)
    return orchestrator.review_file(os.path.join(CASES, filename), config,
                                    scenario)


def main() -> int:
    failures: list[str] = []
    print("=" * 70)
    print("红线断言")
    print("=" * 70)

    print("\n[1] error 级 0 漏报")
    print("-" * 70)
    for filename, rule, line in REDLINE_ERRORS:
        r = review(filename)
        hits = [i for i in r.issues
                if i.rule == rule and i.severity.value == "error"]
        if not hits:
            failures.append(f"漏报: {filename} 的 {rule}")
            print(f"  FAIL  {filename:42} {rule} 未检出")
            continue
        got = hits[0].line
        mark = "PASS" if got == line else "WARN"
        if got != line:
            failures.append(f"行号偏差: {filename} {rule} 期望 {line} 实得 {got}")
        print(f"  {mark}  {filename:42} {rule} @ 第 {got} 行")

    print("\n[2] 正例 0 误报")
    print("-" * 70)
    for filename in CLEAN_CASES:
        for scenario in ("general", "grading"):
            r = review(filename, scenario)
            if r.issues:
                detail = ", ".join(f"{i.rule}@{i.line}" for i in r.issues)
                failures.append(f"误报: {filename}({scenario}) {detail}")
                print(f"  FAIL  {filename:36}{scenario:10} 误报 {detail}")
            else:
                print(f"  PASS  {filename:36}{scenario:10} 无输出")

    print("\n[3] 场景切换")
    print("-" * 70)
    g = review("test_case_10_scenario_rule.py", "general")
    b = review("test_case_10_scenario_rule.py", "grading")
    g_hits = [i for i in g.issues if i.rule == "scenario-rule"]
    b_hits = [i for i in b.issues if i.rule == "scenario-rule"]
    if g_hits:
        failures.append("test_case_10 通用场景应为 0 条")
        print(f"  FAIL  通用场景应 0 条，实得 {len(g_hits)} 条")
    else:
        print("  PASS  通用场景 0 条")
    if len(b_hits) == 1 and b_hits[0].line == 9:
        print("  PASS  批改场景 1 条 @ 第 9 行")
    else:
        failures.append("test_case_10 批改场景应为第 9 行 1 条")
        print(f"  FAIL  批改场景应 1 条@9，实得 "
              f"{[(i.line) for i in b_hits]}")

    print("\n[4] 工具自身无异常")
    print("-" * 70)
    all_files = sorted(f for f in os.listdir(CASES) if f.endswith(".py"))
    err_count = 0
    for filename in all_files:
        r = review(filename)
        if r.tool_errors:
            err_count += len(r.tool_errors)
            for e in r.tool_errors:
                failures.append(f"工具异常: {filename} {e.rule} {e.message}")
                print(f"  FAIL  {filename:42} {e.rule}: {e.message}")
    if err_count == 0:
        print(f"  PASS  {len(all_files)} 个文件评审无 tool_errors")

    print("\n" + "=" * 70)
    if failures:
        print(f"红线未通过，{len(failures)} 项问题:")
        for f in failures:
            print(f"  - {f}")
        print("=" * 70)
        return 1
    print("红线全部通过：error 级 0 漏报，正例 0 误报，场景切换正确。")
    print("=" * 70)
    return 0


if __name__ == "__main__":
    sys.exit(main())
