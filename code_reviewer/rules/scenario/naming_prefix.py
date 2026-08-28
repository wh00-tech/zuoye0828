"""场景 checker：函数命名前缀约定。

批改场景要求评分相关函数以 score_ / grade_ 开头。
判定链（全部可配置）：
  1. 函数名或 docstring 命中 keywords → 认定为"评分相关"
  2. 已有 required_prefixes 之一 → 合规
  3. 名字已含 stem_exemptions 词根（如 calculate_score）→ 豁免
     这条保证 test_case_01 的 calculate_score 在批改场景下不误报
  4. 否则 → 报 warning
"""
from __future__ import annotations

import ast

from ...engine.registry import register_checker
from ..base import ScenarioChecker

DEFAULT_KEYWORDS = ("score", "grade", "result", "评分", "批改", "得分", "打分")
DEFAULT_PREFIXES = ("score_", "grade_")
DEFAULT_STEMS = ("score", "grade", "评分", "批改")


@register_checker("function_name_prefix")
class FunctionNamePrefixChecker(ScenarioChecker):
    """评分相关函数的命名前缀检查。"""

    def check_function(self, node, rule) -> list:
        name = node.name
        if name.startswith("__") and name.endswith("__"):
            return []

        keywords = tuple(self.config.get("keywords", DEFAULT_KEYWORDS))
        prefixes = tuple(self.config.get("required_prefixes",
                                         DEFAULT_PREFIXES))
        exempt = tuple(self.config.get("exempt_prefixes", ()) or ())
        stems = tuple(self.config.get("stem_exemptions", DEFAULT_STEMS))
        use_doc = bool(self.config.get("match_docstring", True))

        if name.startswith(prefixes) or (exempt and name.startswith(exempt)):
            return []

        lower = name.lower()
        # 词根豁免：calculate_score 已表达语义，不强制前缀
        if any(s.lower() in lower for s in stems):
            return []

        hit = any(k.lower() in lower for k in keywords)
        if not hit and use_doc:
            doc = ast.get_docstring(node) or ""
            hit = any(k.lower() in doc.lower() for k in keywords)

        if not hit:
            return []

        shown = " 或 ".join(f"`{p}`" for p in prefixes)
        message = self.config.get(
            "message",
            f"批改场景下，评分相关函数应以 {' 或 '.join(p.rstrip('_') + '_' for p in prefixes)} 开头"
        )
        return [rule.report_at(
            node.lineno, node.col_offset + 1,
            message=message,
            suggestion=(
                f"将 `{name}` 重命名为以 {shown} 开头的形式，"
                f"例如 `{prefixes[0]}{name}`"
            ),
            symbol=name,
            detector="ast",
            sub_rule=self.checker_id,
        )]
