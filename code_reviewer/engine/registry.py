"""规则与场景 checker 注册表。

新增规则 = 新增一个规则类 + 一段配置，调度核心不改动。
"""
from __future__ import annotations

RULES: dict[str, type] = {}
CHECKERS: dict[str, type] = {}


def register(cls):
    """规则类装饰器。"""
    if not getattr(cls, "name", ""):
        raise ValueError(f"{cls.__name__} 缺少 name 属性")
    if cls.name in RULES:
        raise ValueError(f"规则名重复注册: {cls.name}")
    RULES[cls.name] = cls
    return cls


def register_checker(checker_id: str):
    """场景 checker 装饰器。"""
    def deco(cls):
        cls.checker_id = checker_id
        CHECKERS[checker_id] = cls
        return cls
    return deco


def get_rule(name: str):
    return RULES.get(name)


def get_checker(checker_id: str):
    return CHECKERS.get(checker_id)


def all_rule_names() -> list[str]:
    return sorted(RULES)
