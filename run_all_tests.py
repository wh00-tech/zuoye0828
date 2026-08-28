"""一键验证脚本。

直接运行:
    python run_all_tests.py

依次执行：
  1. 红线断言（error 0 漏报 / 正例 0 误报 / 场景切换）
  2. 边界用例回归（76 组）
  3. 与 expected_results.json 逐条比对
  4. 生成全量 JSON 报告到 results/

零外部依赖，仅需 Python 3.9+。
"""
from __future__ import annotations

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable


def run(title: str, args: list[str]) -> int:
    print("\n" + "#" * 78)
    print(f"# {title}")
    print("#" * 78)
    proc = subprocess.run([PY, "-X", "utf8"] + args, cwd=ROOT)
    return proc.returncode


def main() -> int:
    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    steps = [
        ("步骤 1 / 4  红线断言", ["tools/test_redline.py"]),
        ("步骤 2 / 4  边界用例回归", ["tools/test_edge_cases.py"]),
        ("步骤 3 / 4  与标准答案比对", ["tools/compare_expected.py",
                                        "--json-out",
                                        "results/comparison.json"]),
    ]

    codes = {}
    for title, args in steps:
        codes[title] = run(title, args)

    # 步骤 4：生成全量报告
    print("\n" + "#" * 78)
    print("# 步骤 4 / 4  生成全量 JSON 报告")
    print("#" * 78)
    os.makedirs(os.path.join(ROOT, "results"), exist_ok=True)
    c1 = subprocess.run(
        [PY, "-X", "utf8", "-m", "code_reviewer.cli",
         "code_review_testcases", "--scenario", "general",
         "--output-dir", "results/general", "--format", "console"],
        cwd=ROOT).returncode
    c2 = subprocess.run(
        [PY, "-X", "utf8", "-m", "code_reviewer.cli",
         "code_review_testcases/test_case_10_scenario_rule.py",
         "--scenario", "grading",
         "--output-dir", "results/grading", "--format", "console"],
        cwd=ROOT).returncode
    # CLI 检出 error 时返回 1，属预期行为，不计为失败
    codes["步骤 4 / 4  生成全量报告"] = 0 if c1 in (0, 1) and c2 in (0, 1) else 2

    print("\n" + "=" * 78)
    print("总结")
    print("=" * 78)
    failed = [t for t, c in codes.items() if c != 0]
    for title, code in codes.items():
        print(f"  {'通过' if code == 0 else '失败'}  {title}")
    if failed:
        print(f"\n{len(failed)} 个步骤失败。")
        return 1
    print("\n全部通过。报告位于 results/ 目录：")
    print("  results/general/          通用场景各文件报告 + summary.json")
    print("  results/grading/          批改场景报告")
    print("  results/comparison.json   与标准答案的比对明细")
    print("=" * 78)
    return 0


if __name__ == "__main__":
    sys.exit(main())
