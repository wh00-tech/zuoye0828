"""内置默认配置。

以 Python dict 为权威默认值，YAML 文件仅作可选覆盖——
保证 PyYAML 未安装时工具仍可运行（零依赖跑通测试集）。
"""
from __future__ import annotations

BASE_RULES: dict = {
    "assign-in-condition": {
        "enabled": True, "severity": "error", "category": "语法严重错误",
    },
    "unbalanced-bracket": {
        "enabled": True, "severity": "error", "category": "语法严重错误",
    },
    "syntax-error": {
        "enabled": True, "severity": "error", "category": "语法严重错误",
    },
    "undefined-variable": {
        "enabled": True, "severity": "error", "category": "逻辑",
        "options": {"allowed_names": []},
    },
    "unused-variable": {
        "enabled": True, "severity": "warning", "category": "规范",
        "options": {"ignore_prefixes": ["_"], "ignore_names": []},
    },
    "bare-except": {
        "enabled": True, "severity": "warning", "category": "规范",
    },
    "prefer-orjson": {
        "enabled": True, "severity": "warning", "category": "性能",
        "options": {"methods": ["loads", "dumps", "load", "dump"]},
    },
    "unused-import": {
        "enabled": True, "severity": "info", "category": "规范",
        "options": {
            "ignore_modules": [],
            # 标答遗漏项（PRD 裁定 4）：test_case_09 第 8 行 import math
            # 确实未使用，标答只列了 random。工具如实检出并打标，
            # 供比对时区分"标答遗漏"与"工具误报"。
            "baseline_gaps": [
                {"file": "test_case_09_multiple_issues.py",
                 "symbol": "math"},
            ],
        },
    },
    "scenario-rule": {
        "enabled": False, "severity": "warning", "category": "特定场景",
        "options": {"checks": []},
    },
}

# 优先级压制：同一位置命中多条时只保留最具体的一条
SUPPRESSION_ORDER = [
    "assign-in-condition",
    "unbalanced-bracket",
    "syntax-error",
]

SCENARIOS: dict = {
    "general": {
        "description": "通用场景，仅启用基线规则",
        "rules": {},
    },
    "grading": {
        "description": "批改场景：评分相关函数命名约定",
        "rules": {
            "scenario-rule": {
                "enabled": True,
                "severity": "warning",
                "options": {
                    "checks": [
                        {
                            "checker": "function_name_prefix",
                            "enabled": True,
                            "keywords": ["score", "grade", "result",
                                         "评分", "批改", "得分", "打分"],
                            "required_prefixes": ["score_", "grade_"],
                            "stem_exemptions": ["score", "grade",
                                                "评分", "批改"],
                            "match_docstring": True,
                            "message": ("批改场景下，评分相关函数应以 "
                                        "score_ 或 grade_ 开头"),
                        },
                        {
                            "checker": "function_requires_try",
                            "enabled": False,
                            "apply_to_prefixes": ["score_", "grade_"],
                        },
                    ]
                },
            }
        },
    },
    "data_cleaning": {
        "description": "数据清洗场景：零 Python 代码新增场景的示例",
        "rules": {
            "scenario-rule": {
                "enabled": True,
                "severity": "warning",
                "options": {
                    "checks": [
                        {
                            "checker": "function_name_prefix",
                            "enabled": True,
                            "keywords": ["clean", "wash", "filter",
                                         "清洗", "过滤"],
                            "required_prefixes": ["clean_", "preprocess_"],
                            "stem_exemptions": ["clean", "preprocess"],
                            "match_docstring": True,
                            "message": ("数据清洗场景下，清洗相关函数应以 "
                                        "clean_ 或 preprocess_ 开头"),
                        }
                    ]
                },
            }
        },
    },
}
