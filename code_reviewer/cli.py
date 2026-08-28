"""命令行入口。"""
from __future__ import annotations

import argparse
import glob
import logging
import os
import sys

from . import __version__, rules  # noqa: F401 - import 触发规则注册
from .config.loader import load_config
from .engine import orchestrator
from .engine.registry import RULES
from .reporters import json_reporter

log = logging.getLogger("code_reviewer")

SEV_ORDER = {"error": 0, "warning": 1, "info": 2, "never": 99}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="code-review",
        description="面向特定场景的代码评审工具（基于 AST 静态分析）",
    )
    p.add_argument("targets", nargs="*", help="待评审的 .py 文件或目录")
    p.add_argument("--stdin", action="store_true", help="从标准输入读取代码")
    p.add_argument("--scenario", default="general",
                   help="业务场景：general / grading / data_cleaning")
    p.add_argument("--config", help="外部配置文件（YAML 或 JSON）")
    p.add_argument("--format", default="console",
                   choices=["console", "json"], help="输出格式")
    p.add_argument("--output", help="单文件报告输出路径")
    p.add_argument("--output-dir", help="批量报告输出目录")
    p.add_argument("--recursive", action="store_true", help="递归遍历目录")
    p.add_argument("--fail-on", default="error",
                   choices=["error", "warning", "info", "never"],
                   help="达到该级别时退出码为 1")
    p.add_argument("--verbose", "-v", action="store_true", help="输出调试日志")
    p.add_argument("--list-rules", action="store_true", help="列出生效规则")
    p.add_argument("--version", action="version",
                   version=f"code-review {__version__}")
    return p


def setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    root = logging.getLogger("code_reviewer")
    root.setLevel(level)
    try:
        os.makedirs("logs", exist_ok=True)
        fh = logging.FileHandler(os.path.join("logs", "review.log"),
                                 encoding="utf-8")
        fh.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
        root.addHandler(fh)
    except OSError:
        pass          # 日志不可写不应阻断评审
    if verbose:
        sh = logging.StreamHandler(sys.stderr)
        sh.setFormatter(logging.Formatter("%(levelname)-7s %(message)s"))
        root.addHandler(sh)


def collect_targets(args) -> list[str]:
    out: list[str] = []
    for t in args.targets:
        if os.path.isdir(t):
            pattern = "**/*.py" if args.recursive else "*.py"
            out.extend(sorted(glob.glob(os.path.join(t, pattern),
                                        recursive=args.recursive)))
        elif os.path.isfile(t):
            if t.lower().endswith(".py"):
                out.append(t)
            else:
                log.warning("跳过非 Python 文件: %s", t)
        else:
            log.error("目标不存在: %s", t)
    return out


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_logging(args.verbose)

    try:
        config = load_config(args.scenario, args.config)
    except ValueError as exc:
        print(f"配置错误: {exc}", file=sys.stderr)
        return 2

    if args.list_rules:
        print(f"场景: {args.scenario}")
        for name, spec in sorted(config["rules"].items()):
            state = "开" if spec.get("enabled", True) else "关"
            cls = RULES.get(name)
            chans = (",".join(c.name.lower() for c in type(cls.required_channels)
                              if c.value and c in cls.required_channels)
                     if cls else "-")
            print(f"  [{state}] {name:22} {spec.get('severity',''):8} "
                  f"通道={chans}")
        return 0

    reviews = []
    if args.stdin:
        source = sys.stdin.read()
        reviews.append(orchestrator.review_source(
            source, "<stdin>", config, args.scenario))
    else:
        paths = collect_targets(args)
        if not paths:
            print("未找到可评审的 Python 文件", file=sys.stderr)
            return 2
        for path in paths:
            reviews.append(orchestrator.review_file(
                path, config, args.scenario))

    reports = [json_reporter.build_report(r, args.scenario) for r in reviews]

    if args.output_dir:
        os.makedirs(args.output_dir, exist_ok=True)
        for review, rep in zip(reviews, reports):
            base = os.path.splitext(os.path.basename(review.ctx.path))[0]
            json_reporter.dump(
                rep, os.path.join(args.output_dir, f"{base}_result.json"))
        json_reporter.dump(
            json_reporter.build_summary(reports, args.scenario),
            os.path.join(args.output_dir, "summary.json"))
        print(f"报告已写入 {args.output_dir}")

    if args.format == "json":
        payload = (reports[0] if len(reports) == 1
                   else json_reporter.build_summary(reports, args.scenario))
        text = json_reporter.dump(payload, args.output)
        if not args.output:
            print(text)
    else:
        _print_console(reviews)
        if args.output:
            payload = (reports[0] if len(reports) == 1
                       else json_reporter.build_summary(reports, args.scenario))
            json_reporter.dump(payload, args.output)

    return _exit_code(reports, args.fail_on)


def _print_console(reviews) -> None:
    total = {"error": 0, "warning": 0, "info": 0}
    for review in reviews:
        path = review.ctx.path.replace("\\", "/")
        if not review.issues and not review.tool_errors:
            print(f"✓ {path}  无问题")
            continue
        print(f"\n{path}")
        for i in review.issues:
            total[i.severity.value] += 1
            col = i.column or 1
            print(f"  {path}:{i.line}:{col}  "
                  f"{i.severity.value:8} {i.rule:22} {i.message}")
            print(f"      建议: {i.suggestion}")
        for e in review.tool_errors:
            print(f"  [工具异常] {e.rule}: {e.error_type} {e.message}")
    print(f"\n合计: error {total['error']} / "
          f"warning {total['warning']} / info {total['info']}")


def _exit_code(reports: list[dict], fail_on: str) -> int:
    if fail_on == "never":
        return 0
    threshold = SEV_ORDER[fail_on]
    for rep in reports:
        for sev, n in rep["summary"]["by_severity"].items():
            if n and SEV_ORDER[sev] <= threshold:
                return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
