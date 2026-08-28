"""配置加载：内置默认 → YAML 覆盖 → 场景覆盖 → CLI 覆盖。"""
from __future__ import annotations

import copy
import json
import logging
import os

from ..engine.models import Severity
from .defaults import BASE_RULES, SCENARIOS

log = logging.getLogger(__name__)


def load_config(scenario: str = "general", config_path: str | None = None,
                cli_overrides: dict | None = None) -> dict:
    """构建生效配置。

    优先级：CLI > 场景 > 外部配置文件 > 内置默认。
    """
    cfg = {"rules": copy.deepcopy(BASE_RULES), "scenario": scenario}

    if config_path:
        external = _read_file(config_path)
        if external:
            _merge(cfg, external)

    scen = _resolve_scenario(scenario, cfg)
    if scen is None:
        raise ValueError(
            f"未知场景: {scenario}；可选 {', '.join(sorted(_scenario_names(cfg)))}"
        )
    _merge(cfg, {"rules": scen.get("rules", {})})

    if cli_overrides:
        _merge(cfg, cli_overrides)

    _validate(cfg)
    return cfg


def _scenario_names(cfg: dict) -> list[str]:
    names = set(SCENARIOS)
    names.update(cfg.get("scenarios", {}) or {})
    return sorted(names)


def _resolve_scenario(name: str, cfg: dict) -> dict | None:
    """解析场景定义，支持 extends 继承。"""
    pool = dict(SCENARIOS)
    pool.update(cfg.get("scenarios", {}) or {})
    if name not in pool:
        return None

    chain: list[dict] = []
    seen: set[str] = set()
    cur = name
    while cur and cur in pool and cur not in seen:
        seen.add(cur)
        node = pool[cur]
        chain.append(node)
        cur = node.get("extends")

    merged: dict = {"rules": {}}
    for node in reversed(chain):     # 父在前，子覆盖父
        _merge(merged, {"rules": node.get("rules", {})})
    return merged


def _read_file(path: str) -> dict | None:
    if not os.path.isfile(path):
        log.warning("配置文件不存在，使用内置默认: %s", path)
        return None
    try:
        text = open(path, encoding="utf-8").read()
    except OSError as exc:
        log.warning("配置文件读取失败(%s)，使用内置默认: %s", exc, path)
        return None

    if path.lower().endswith(".json"):
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            log.warning("配置 JSON 解析失败: %s", exc)
            return None

    try:
        import yaml
    except ImportError:
        log.warning("未安装 PyYAML，跳过 YAML 配置 %s（使用内置默认）", path)
        return None
    try:
        return yaml.safe_load(text) or {}
    except Exception as exc:          # noqa: BLE001
        log.warning("配置 YAML 解析失败: %s", exc)
        return None


def _merge(dst: dict, src: dict) -> dict:
    """深度合并，src 覆盖 dst。"""
    for k, v in (src or {}).items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _merge(dst[k], v)
        else:
            dst[k] = copy.deepcopy(v)
    return dst


def _validate(cfg: dict) -> None:
    """校验规则名与 severity 合法性。"""
    from ..engine.registry import RULES

    for name, spec in (cfg.get("rules") or {}).items():
        if not isinstance(spec, dict):
            raise ValueError(f"规则 {name} 的配置必须是字典")
        if name not in RULES and name not in BASE_RULES:
            log.warning("配置中出现未注册的规则名: %s（已忽略）", name)
        if "severity" in spec:
            Severity.parse(spec["severity"])    # 非法值抛错


def enabled_rules(cfg: dict) -> dict:
    return {
        n: s for n, s in (cfg.get("rules") or {}).items()
        if s.get("enabled", True)
    }
