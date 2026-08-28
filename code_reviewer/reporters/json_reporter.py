"""JSON 报告生成。权威输出格式，用于与标准答案自动比对。"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone

SCHEMA_VERSION = "1.0"
TOOL_NAME = "code-reviewer"
TOOL_VERSION = "0.1.0"


def build_report(review, scenario: str = "general") -> dict:
    """单文件报告。键顺序固定。"""
    issues = review.issues
    by_sev = Counter(i.severity.value for i in issues)
    by_rule = Counter(i.rule for i in issues)

    return {
        "schema_version": SCHEMA_VERSION,
        "tool": {"name": TOOL_NAME, "version": TOOL_VERSION},
        "generated_at": datetime.now(timezone.utc)
                                .astimezone().isoformat(timespec="seconds"),
        "scenario": scenario,
        "target": {
            "path": review.ctx.path.replace("\\", "/"),
            "language": "python",
            "total_lines": len(review.ctx.lines),
            "sha256": review.sha256,
            "parse_status": review.ctx.parse_status,
            "channels": [c.name.lower() for c in type(review.ctx.channels)
                         if c.value and c in review.ctx.channels],
        },
        "summary": {
            "total": len(issues),
            "by_severity": {
                "error": by_sev.get("error", 0),
                "warning": by_sev.get("warning", 0),
                "info": by_sev.get("info", 0),
            },
            "by_rule": dict(sorted(by_rule.items())),
        },
        "issues": [i.to_dict() for i in issues],
        "tool_errors": [e.to_dict() for e in review.tool_errors],
        "skipped_rules": review.skipped_rules,
    }


def build_summary(reports: list[dict], scenario: str = "general") -> dict:
    """批量汇总报告。"""
    sev = Counter()
    rules = Counter()
    files = []
    for rep in reports:
        s = rep["summary"]["by_severity"]
        sev.update(s)
        rules.update(rep["summary"]["by_rule"])
        files.append({
            "path": rep["target"]["path"],
            "parse_status": rep["target"]["parse_status"],
            "total": rep["summary"]["total"],
            "by_severity": s,
        })
    return {
        "schema_version": SCHEMA_VERSION,
        "tool": {"name": TOOL_NAME, "version": TOOL_VERSION},
        "generated_at": datetime.now(timezone.utc)
                                .astimezone().isoformat(timespec="seconds"),
        "scenario": scenario,
        "file_count": len(reports),
        "summary": {
            "total": sum(sev.values()),
            "by_severity": {
                "error": sev.get("error", 0),
                "warning": sev.get("warning", 0),
                "info": sev.get("info", 0),
            },
            "by_rule": dict(sorted(rules.items())),
        },
        "files": files,
    }


def dump(data: dict, path: str | None = None) -> str:
    """序列化；给了 path 则同时落盘。"""
    text = json.dumps(data, ensure_ascii=False, indent=2)
    if path:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    return text
