"""
verification.py — 四真相校验（design-v2 第十七章：Code/Semantic/Ontological/Intent Truth）

对照：找不一致
  ❌ Code 与 Ontology 不一致  -> 未映射到任何概念的代码符号（潜在新概念）
  ⚠️ Semantic 与 Intent 不一致 -> 需求未被代码满足（缺口）
  ⚠️ Code 没有实现 Intent      -> 同上
  ⚠️ Ontology 发现新概念       -> 同上反向

并产出：意图符合度（design-v1 第十四章，拆成 功能/流程/规则/边界/异常/测试 覆盖）
       架构漂移（design-v1 第十六章：API 直连数据层等）
"""
from __future__ import annotations

from typing import Optional

from .ontology import Ontology


def check_constraints(ontology: Ontology, state_transitions: list) -> dict:
    """约束/不变量自动校验（design-v2 约束不再只声明不检查）。

    返回 {rule_id: {violated, checkable, method, evidence:[...]}}。
    - 带 allow/forbid 的规则视为状态机约束，用代码里的状态转换实际校验（checkable=True）。
    - 其它规则无自动检查器，标记 checkable=False（声明式，需人工/运行时校验），
      绝不伪造"通过"。
    """
    results: dict = {}
    for r in ontology.rules():
        rid = r["id"]
        forbid = r.get("forbid", []) or []
        allow = r.get("allow", []) or []
        evidence: list = []
        violated = False
        if forbid or allow:
            for t in state_transitions:
                if t.get("from") is None:
                    continue  # 无条件赋值无法判定是否违反 forbid
                pair = f"{t['from']}->{t['to']}"
                if pair in forbid:
                    violated = True
                    evidence.append(
                        f"违反禁止转换 {pair} · {t.get('func')} @ {t.get('file')}:{t.get('line')}"
                    )
                elif pair in allow:
                    evidence.append(
                        f"合法转换 {pair} · {t.get('func')} @ {t.get('file')}:{t.get('line')}"
                    )
            results[rid] = {
                "violated": violated,
                "checkable": True,
                "method": "state_machine",
                "evidence": evidence or ["未检测到相关状态转换（当前代码未违反该约束）"],
            }
        else:
            results[rid] = {
                "violated": False,
                "checkable": False,
                "method": "declared",
                "evidence": ["该规则无自动检查器，需人工/运行时校验（声明式）"],
            }
    return results


def _detect_cycles(nodes_by_id: dict, edges: list) -> list:
    """对 calls 有向图做 DFS，返回所有检测到的环（每条环为节点名列表，去重）。"""
    adj: dict = {}
    for e in edges:
        if e["type"] != "calls":
            continue
        adj.setdefault(e["src"], set()).add(e["dst"])
    cycles: list = []
    seen_cycles = set()
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {nid: WHITE for nid in nodes_by_id}
    stack: list = []

    def dfs(u):
        color[u] = GRAY
        stack.append(u)
        for v in adj.get(u, ()):
            if v not in color:
                continue
            if color[v] == GRAY:
                # 找到环：stack 中从 v 到 u
                idx = stack.index(v)
                cyc = stack[idx:] + [v]
                key = "->".join(c[:24] for c in cyc)
                if key not in seen_cycles:
                    seen_cycles.add(key)
                    cycles.append([nodes_by_id.get(c, {}).get("name", c) for c in cyc])
            elif color[v] == WHITE:
                dfs(v)
        stack.pop()
        color[u] = BLACK

    for nid in list(color):
        if color[nid] == WHITE:
            dfs(nid)
    return cycles


def verify(kg, project_id: str, ontology: Ontology) -> dict:
    nodes = kg.get_nodes(project_id)
    flows = kg.get_flows(project_id)
    rules = kg.get_rules(project_id)
    reqs = kg.get_requirements(project_id)

    # 全局已实现步骤（节点 -> 本体映射 -> 步骤）
    implemented_steps: set = set()
    mapped_concepts: set = set()
    unmapped: list = []
    for n in nodes:
        mp = ontology.map_symbol(n["name"], n.get("file", ""))
        if not mp["entities"] and not mp["flows"] and not mp["rules"]:
            # 仅统计"业务语义"层面的未映射（跳过纯模块/工具符号噪声）
            if n["kind"] in ("class", "function", "api"):
                unmapped.append({"id": n["id"], "name": n["name"], "kind": n["kind"], "file": n.get("file")})
            continue
        mapped_concepts.update(mp["entities"])
        for fl, steps in mp["steps"].items():
            implemented_steps.update(steps)

    # 流程已满足步骤
    flow_satisfied = {}
    for fl in flows:
        fl_name = fl["name"]
        sat = [s for s in fl.get("steps", []) if s in implemented_steps]
        flow_satisfied[fl_name] = sat

    # 需求状态
    req_status = []
    satisfied_count = 0
    for r in reqs:
        sb = set(r.get("satisfied_by", []))
        if not sb:
            status = "unverifiable"
            ev = []
        else:
            missing = sorted(sb - implemented_steps)
            status = "satisfied" if not missing else "gap"
            ev = [f"已实现步骤: {sorted(sb & implemented_steps)}", f"缺失步骤: {missing}"]
            if status == "satisfied":
                satisfied_count += 1
        req_status.append({
            "id": r["id"], "text": r.get("text"), "status": status,
            "satisfied_by": sorted(sb), "evidence": ev,
        })

    # 意图符合度（design-v1 第十四章拆解）
    n_req = len(reqs) or 1
    functional = round(100 * satisfied_count / n_req)
    n_flow = len(flows) or 1
    flow_cov = round(100 * sum(1 for v in flow_satisfied.values() if v) / n_flow)
    n_rule = len(rules) or 1
    rule_cov = round(100 * sum(1 for r in rules if not r.get("violated")) / n_rule)
    # 代理指标：边界=有 forbid 的规则未被违反；异常=有测试符号；测试=test 节点存在
    boundary = round(100 * sum(1 for r in rules if r.get("forbid") and not r.get("violated")) / max(1, sum(1 for r in rules if r.get("forbid"))))
    has_tests = any(n["kind"] == "function" and "test" in n["name"].lower() for n in nodes)
    test_cov = 60 if has_tests else 20
    exception_cov = 50  # 演示：异常路径覆盖需运行时追踪，默认中

    coverage = {
        "functional": functional,
        "flow": flow_cov,
        "rule": rule_cov,
        "boundary": boundary,
        "exception": exception_cov,
        "test": test_cov,
    }
    intent_coverage = round(sum(coverage.values()) / len(coverage))

    # 架构漂移（design-v1 第十六章）：API 直接调用数据层（class 名含 Repository/Dao/Model）
    drift = []
    edges = kg.get_edges(project_id)
    nodes_by_id = {n["id"]: n for n in nodes}
    for e in edges:
        if e["type"] != "calls":
            continue
        src = nodes_by_id.get(e["src"]); dst = nodes_by_id.get(e["dst"])
        if not src or not dst:
            continue
        if src.get("kind") == "api" and dst.get("kind") == "class" and any(
            k in dst.get("name", "") for k in ("Repository", "Dao", "Mapper", "Model")
        ):
            drift.append({
                "rule_id": "api_not_direct_repo", "severity": "medium",
                "desc": f"{src['name']} 直接访问数据层 {dst['name']}",
                "evidence": f"{dst.get('file')}:{dst.get('line')}",
            })

    # 约束校验汇总（来自已持久化的 rules：含真实 violated / checkable / method）
    constraints = []
    violated_rules = 0
    for r in rules:
        if r.get("violated"):
            violated_rules += 1
        constraints.append({
            "id": r["id"], "desc": r.get("desc"), "severity": r.get("severity"),
            "violated": bool(r.get("violated")), "checkable": bool(r.get("checkable", True)),
            "method": r.get("method", "declared"), "allow": r.get("allow", []),
            "forbid": r.get("forbid", []), "evidence": r.get("evidence", []),
        })

    # 循环依赖漂移（design-v1 第十六章扩展）：调用图中出现环通常是架构腐化信号
    cycles = _detect_cycles(nodes_by_id, edges)
    for cyc in cycles:
        drift.append({
            "rule_id": "cyclic_dependency", "severity": "high",
            "desc": "检测到循环调用依赖：" + " → ".join(cyc),
            "evidence": "calls graph cycle",
        })

    return {
        "code_vs_ontology": {
            "unmapped_symbols": unmapped[:50],
            "unmapped_count": len(unmapped),
            "mapped_concepts": sorted(mapped_concepts),
        },
        "semantic_vs_intent": {
            "requirements": req_status,
            "coverage": coverage,
            "intent_coverage_pct": intent_coverage,
        },
        "constraints": constraints,
        "constraints_violated": violated_rules,
        "drift": drift,
        "flow_satisfied": flow_satisfied,
        "summary": {
            "requirements_total": len(reqs),
            "requirements_satisfied": satisfied_count,
            "flows_total": len(flows),
            "rules_total": len(rules),
            "rules_violated": violated_rules,
            "drift_total": len(drift),
            "unmapped_total": len(unmapped),
            "intent_coverage_pct": intent_coverage,
        },
    }
