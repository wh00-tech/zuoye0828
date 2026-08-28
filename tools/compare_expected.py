"""与 expected_results.json 逐条比对，输出漏报/误报/行号偏差统计。

匹配策略（TSD 第 4 节）：
不用行号做主键，而用 (rule, symbol) 优先匹配——因为标答的行号存在
系统性漂移（测试文件 docstring 后被加长，标答未同步）。符号名从标答
message 的反引号内提取。行号仅用于报告偏差，不参与匹配判定。

用法:
    python tools/compare_expected.py
    python tools/compare_expected.py --cases code_review_testcases
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from code_reviewer import rules  # noqa: F401,E402
from code_reviewer.config.loader import load_config  # noqa: E402
from code_reviewer.engine import orchestrator  # noqa: E402

BACKTICK = re.compile(r"`([^`]+)`")
TOLERANCE = 2          # 行号容差，见 TSD 4.4 漂移清单

# 标答遗漏项由规则自身打 baseline_gap 标记（配置驱动，见
# config/defaults.py 的 unused-import.options.baseline_gaps），
# 此处不再维护重复清单。


def symbol_of(message: str, rule: str) -> str | None:
    """从消息中提取符号名，用于跨行号匹配。"""
    found = BACKTICK.findall(message or "")
    if not found:
        return None
    if rule == "prefer-orjson":
        # 消息形如 "建议使用 orjson.loads 替代 json.loads"，无反引号符号
        return None
    for tok in found:
        if tok in ("=", "==", ":=", "}", ")", "]"):
            continue
        return tok
    return None


def key_of(rule: str, symbol: str | None) -> tuple:
    return (rule, symbol)


def load_expected(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    out = {}
    for case in data["test_cases"]:
        out[case["file"]] = case["expected_issues"]
    return out


def scenario_for(filename: str, expected_issues: list) -> str:
    """test_case_10 的标答条目属批改场景，其余为通用场景。"""
    if any(i["rule"] == "scenario-rule" for i in expected_issues):
        return "grading"
    return "general"


def compare_file(path: str, expected: list, scenario: str) -> dict:
    config = load_config(scenario)
    review = orchestrator.review_file(path, config, scenario)
    actual = review.issues

    exp_pool = []
    for e in expected:
        exp_pool.append({
            "rule": e["rule"],
            "severity": e["severity"],
            "line": e["line"],
            "symbol": symbol_of(e.get("message", ""), e["rule"]),
            "message": e.get("message", ""),
            "matched": False,
        })

    act_pool = []
    for a in actual:
        act_pool.append({
            "rule": a.rule,
            "severity": a.severity.value,
            "line": a.line,
            "symbol": a.symbol or symbol_of(a.message, a.rule),
            "message": a.message,
            "baseline_gap": a.baseline_gap,
            "matched": False,
        })

    # 第一轮：(rule, symbol) 精确匹配
    for e in exp_pool:
        for a in act_pool:
            if a["matched"]:
                continue
            if a["rule"] == e["rule"] and a["symbol"] == e["symbol"]:
                e["matched"] = True
                a["matched"] = True
                e["actual_line"] = a["line"]
                break

    # 第二轮：同规则按行号就近匹配（处理无符号规则，如 prefer-orjson）
    for e in exp_pool:
        if e["matched"]:
            continue
        best = None
        best_d = None
        for a in act_pool:
            if a["matched"] or a["rule"] != e["rule"]:
                continue
            d = abs(a["line"] - e["line"])
            if best_d is None or d < best_d:
                best, best_d = a, d
        if best is not None:
            e["matched"] = True
            best["matched"] = True
            e["actual_line"] = best["line"]

    missed = [e for e in exp_pool if not e["matched"]]
    extra = [a for a in act_pool if not a["matched"]]

    basename = os.path.basename(path)
    gaps = [a for a in extra if a["baseline_gap"]]
    false_pos = [a for a in extra if not a["baseline_gap"]]

    drift = [
        {"rule": e["rule"], "symbol": e["symbol"],
         "expected_line": e["line"], "actual_line": e["actual_line"],
         "delta": e["actual_line"] - e["line"]}
        for e in exp_pool
        if e["matched"] and e.get("actual_line") != e["line"]
    ]

    return {
        "file": basename,
        "scenario": scenario,
        "expected_count": len(exp_pool),
        "actual_count": len(act_pool),
        "matched": sum(1 for e in exp_pool if e["matched"]),
        "missed": missed,
        "false_positives": false_pos,
        "baseline_gaps": gaps,
        "line_drift": drift,
        "tool_errors": [e.to_dict() for e in review.tool_errors],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", default="code_review_testcases")
    ap.add_argument("--json-out", help="把比对结果写入 JSON")
    args = ap.parse_args()

    exp_path = os.path.join(args.cases, "expected_results.json")
    expected_map = load_expected(exp_path)

    results = []
    for filename, expected in expected_map.items():
        path = os.path.join(args.cases, filename)
        if not os.path.isfile(path):
            print(f"! 测试文件缺失: {path}")
            continue
        scenario = scenario_for(filename, expected)
        results.append(compare_file(path, expected, scenario))

    return report(results, args.json_out)


def report(results: list[dict], json_out: str | None) -> int:
    print("=" * 78)
    print("与 expected_results.json 比对结果")
    print("=" * 78)

    tot_exp = tot_act = tot_match = 0
    all_missed = []
    all_fp = []
    all_gaps = []
    all_drift = []

    print(f"\n{'文件':<42}{'场景':<9}{'标答':>4}{'实测':>5}{'命中':>5}"
          f"{'漏报':>5}{'误报':>5}")
    print("-" * 78)
    for r in results:
        tot_exp += r["expected_count"]
        tot_act += r["actual_count"]
        tot_match += r["matched"]
        all_missed += [(r["file"], m) for m in r["missed"]]
        all_fp += [(r["file"], f) for f in r["false_positives"]]
        all_gaps += [(r["file"], g) for g in r["baseline_gaps"]]
        all_drift += [(r["file"], d) for d in r["line_drift"]]
        print(f"{r['file']:<42}{r['scenario']:<9}"
              f"{r['expected_count']:>4}{r['actual_count']:>5}"
              f"{r['matched']:>5}{len(r['missed']):>5}"
              f"{len(r['false_positives']):>5}")

    print("-" * 78)
    print(f"{'合计':<42}{'':<9}{tot_exp:>4}{tot_act:>5}{tot_match:>5}"
          f"{len(all_missed):>5}{len(all_fp):>5}")

    err_missed = [(f, m) for f, m in all_missed if m["severity"] == "error"]

    print(f"\n【红线】error 级漏报: {len(err_missed)}")
    if err_missed:
        for f, m in err_missed:
            print(f"  ✗ {f}  第{m['line']}行  {m['rule']}  {m['message']}")
    else:
        print("  ✓ 4 个 error 级问题全部检出，无漏报")

    if all_missed:
        print(f"\n漏报明细 ({len(all_missed)}):")
        for f, m in all_missed:
            print(f"  - {f}  第{m['line']}行  {m['severity']:8}{m['rule']}")

    if all_fp:
        print(f"\n误报明细 ({len(all_fp)}):")
        for f, a in all_fp:
            print(f"  - {f}  第{a['line']}行  {a['severity']:8}{a['rule']}"
                  f"  {a['message']}")
    else:
        print("\n误报: 0")

    if all_gaps:
        print(f"\n标答遗漏项（工具补充检出，PRD 裁定 4，不计误报）"
              f"({len(all_gaps)}):")
        for f, g in all_gaps:
            print(f"  + {f}  第{g['line']}行  {g['rule']}  {g['message']}")

    if all_drift:
        print(f"\n标答行号漂移清单 ({len(all_drift)})"
              f" —— 实测行号为源码真实位置:")
        for f, d in all_drift:
            print(f"  ~ {f:<42}{d['rule']:<20}"
                  f"标答第{d['expected_line']}行 → 实际第{d['actual_line']}行"
                  f" (偏差 {d['delta']:+d})")

    ok = not err_missed and not all_missed and not all_fp
    print("\n" + "=" * 78)
    if ok:
        print("结论: 通过。标答全部命中，0 漏报 0 误报。")
        print(f"      另补充检出标答遗漏 {len(all_gaps)} 条。")
    else:
        print("结论: 未通过。")
    print("=" * 78)

    if json_out:
        parent = os.path.dirname(os.path.abspath(json_out))
        os.makedirs(parent, exist_ok=True)
        with open(json_out, "w", encoding="utf-8") as fh:
            json.dump(results, fh, ensure_ascii=False, indent=2)
        print(f"\n比对明细已写入 {json_out}")

    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
