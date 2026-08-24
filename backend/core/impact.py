"""
impact.py — 影响分析（design-v2 第十三章：影响分析"三圈" + 风险分）

给定发生变更的"代码符号"，沿本体关系传播：
  第一圈 代码影响 : 调用方/被调用方/数据/测试（图 BFS）
  第二圈 业务影响 : 模块 -> 功能 -> 主流程 -> 业务规则（语义映射）
  第三圈 意图影响 : 业务规则 -> 需求 -> 用户目标（意图映射）

并给出 Risk Score（design-v1 第二十五章）：调用方数量 + 核心流程 + 业务规则 + 数据 + 外部接口。
"""
from __future__ import annotations

from typing import Optional

from .ontology import Ontology


def _symbols_by_name(kg, project_id: str, names: list[str]) -> list[dict]:
    nodes = kg.get_nodes(project_id)
    by_name = {}
    for n in nodes:
        by_name.setdefault(n["name"], []).append(n)
    out = []
    for nm in names:
        out.extend(by_name.get(nm, []))
    return out


def analyze_impact(kg, project_id: str, ontology: Ontology, changed_names: list[str], max_depth: int = 2) -> dict:
    """返回三圈影响 + 风险分。"""
    nodes = kg.get_nodes(project_id)
    edges = kg.get_edges(project_id)
    name_to_ids = {}
    for n in nodes:
        name_to_ids.setdefault(n["name"], []).append(n["id"])

    changed_ids = set()
    for nm in changed_names:
        changed_ids.update(name_to_ids.get(nm, []))

    # ---- 第一圈：代码影响（图 BFS over calls/callees） ----
    # 构建邻接
    adj_out, adj_in = {}, {}
    for e in edges:
        if e["type"] in ("calls", "depends_on", "reads", "writes", "triggers"):
            adj_out.setdefault(e["src"], set()).add((e["dst"], e["type"]))
            adj_in.setdefault(e["dst"], set()).add((e["src"], e["type"]))

    code_impact_ids = set(changed_ids)
    frontier = list(changed_ids)
    for _ in range(max_depth):
        nxt = []
        for nid in frontier:
            for (other, _t) in adj_out.get(nid, set()):
                if other not in code_impact_ids:
                    code_impact_ids.add(other); nxt.append(other)
            for (other, _t) in adj_in.get(nid, set()):
                if other not in code_impact_ids:
                    code_impact_ids.add(other); nxt.append(other)
        frontier = nxt
        if not frontier:
            break

    # fan-in（用于风险）
    fan_in = {nid: len(adj_in.get(nid, set())) for nid in name_to_ids}

    # ---- 第二圈：业务影响（语义映射） ----
    flow_hits: dict[str, set] = {}
    rule_hits: set = set()
    affected_flows, affected_rules = [], []
    for nid in code_impact_ids:
        node = next((n for n in nodes if n["id"] == nid), None)
        if not node:
            continue
        mp = ontology.map_symbol(node["name"], node.get("file", ""))
        for fl in mp["flows"]:
            flow_hits.setdefault(fl, set()).update(mp["steps"].get(fl, []))
        for r in mp["rules"]:
            rule_hits.add(r)
    for fl, steps in flow_hits.items():
        affected_flows.append({"flow": fl, "matched_steps": sorted(steps)})
    affected_rules = sorted(rule_hits)

    # ---- 第三圈：意图影响（需求映射） ----
    reqs = kg.get_requirements(project_id)
    affected_reqs = []
    implemented_from_flows = set()
    for v in flow_hits.values():
        implemented_from_flows.update(v)
    for r in reqs:
        sb = set(r.get("satisfied_by", []))
        if sb & implemented_from_flows or sb & rule_hits:
            affected_reqs.append(r["id"])

    # ---- 风险分（design-v1 第二十五章 + 评审补齐：增加数据/外部接口维度） ----
    # 数据维度：变更符号是否触及数据层（Repository/Dao/Model/DB）
    # 外部维度：变更符号是否触发外部调用（http/fetch/request/grpc/axios/mq）
    DATA_HINTS = ("repository", "repo", "dao", "mapper", "model", "db", "store", "persist", "save", "insert", "update", "delete")
    EXT_HINTS = ("http", "fetch", "request", "axios", "grpc", "mq", "publish", "send_", "notify", "client", "sdk")

    def _touches(nm: str, hints) -> bool:
        low = nm.lower()
        return any(h in low for h in hints)

    risk_items = []
    for nm in changed_names:
        for nid in name_to_ids.get(nm, []):
            fi = len(adj_in.get(nid, set()))
            node = next((n for n in nodes if n["id"] == nid), None)
            mp = ontology.map_symbol(node["name"], node.get("file", "")) if node else {"flows": [], "rules": []}
            data_hit = _touches(nm, DATA_HINTS)
            ext_hit = _touches(nm, EXT_HINTS)
            # 加权：基础 30 + 调用方 + 流程 + 规则 + 数据层 + 外部接口
            score = min(100, 30 + 10 * fi + 25 * len(mp["flows"]) + 20 * len(mp["rules"])
                        + (15 if data_hit else 0) + (10 if ext_hit else 0))
            risk_items.append({
                "symbol": nm, "fan_in": fi, "flows": mp["flows"],
                "rules": mp["rules"], "touches_data": data_hit, "touches_external": ext_hit,
                "risk_score": score,
            })
    max_risk = max([r["risk_score"] for r in risk_items], default=0)

    return {
        "changed_symbols": changed_names,
        "circle1_code": {
            "affected_symbols": len(code_impact_ids),
            "ids": sorted(code_impact_ids),
        },
        "circle2_business": {
            "flows": affected_flows,
            "rules": affected_rules,
        },
        "circle3_intent": {
            "requirements": affected_reqs,
        },
        "risk": {
            "max_risk_score": max_risk,
            "dimensions": ["fan_in", "flows", "rules", "data_layer", "external_interface"],
            "items": sorted(risk_items, key=lambda x: -x["risk_score"]),
            "level": "high" if max_risk >= 70 else ("medium" if max_risk >= 40 else "low"),
        },
    }
