"""
agents/ — 4 个独立 Agent 角色（design-v1 第六章 + 评审补齐项 #16）

把单次"理解项目"的串行 turn 拆成 4 个语义角色，每个 Agent 负责一个阶段，
保持单进程编排（参考 Codex 的 core 把采样循环与工具运行时解耦）。

  ObserverAgent     : Observe   —— 抽取代码事实（parser）
  MapperAgent       : Map       —— 事实 -> 知识图谱节点/边 + 本体映射
  HypothesizerAgent : Hypothesize —— 由本体推导流程/规则/需求
  VerifierAgent     : Verify    —— 四真相校验（缺口/漂移/意图符合度）
  ImpactAgent       : Impact    —— （增量）三圈影响分析 + 风险分

每个 Agent 都有清晰输入/输出契约，可独立测试、可替换为 LLM 增强实现。
"""
from __future__ import annotations

import os
from typing import Callable, Optional

from .. import parser as parser_mod
from .. import impact as impact_mod
from ..ontology import Ontology
from ..knowledge_graph import KnowledgeGraph
from .. import verification as verification_mod


class ObserverAgent:
    """Observe：抽取代码事实（确定性，evidence_level=L1/L2）。"""

    def run(self, repo_path: str, emit: Optional[Callable[[str, dict], None]] = None) -> parser_mod.Facts:
        facts = parser_mod.extract(repo_path)
        if emit:
            emit("stage", {"step": "observe", "msg": f"得到 {len(facts.symbols)} 符号、{len(facts.calls)} 调用、{len(facts.routes)} API"})
        return facts


class MapperAgent:
    """Map：事实 -> 知识图谱节点/边 + 本体映射。"""

    def run(self, kg: KnowledgeGraph, pid: str, ontology: Ontology, facts: parser_mod.Facts,
            emit: Optional[Callable[[str, dict], None]] = None) -> dict:
        name_to_ids: dict[str, list[str]] = {}
        for s in facts.symbols:
            name_to_ids.setdefault(s["name"], []).append(s["id"])

        for s in facts.symbols:
            mp = ontology.map_symbol(s["name"], s.get("file", ""))
            kind = s["kind"]
            if s["kind"] in ("class", "function") and mp["entities"]:
                kind = "component" if s["kind"] == "class" else "function"
            kg.upsert_node(pid, {
                "id": s["id"], "kind": kind, "name": s["name"], "file": s.get("file"),
                "line": s.get("line", 0), "end_line": s.get("end_line", 0),
                "doc": s.get("doc", ""), "confidence": 1.0, "source_type": s.get("evidence_level", "L1"),
                "evidence": [f"{s.get('file')}:{s.get('line')}"],
            })
            if emit:
                emit("node", {"id": s["id"], "name": s["name"], "kind": kind})

        for c in facts.calls:
            callee_ids = name_to_ids.get(c["callee"])
            if callee_ids:
                dst = callee_ids[0]
            else:
                dst = f"<external>::{c['callee']}"
                if all(n["id"] != dst for n in kg.get_nodes(pid)):
                    kg.upsert_node(pid, {
                        "id": dst, "kind": "function", "name": c["callee"], "file": c.get("file"),
                        "line": c.get("line", 0), "end_line": c.get("line", 0), "doc": "",
                        "confidence": 0.4, "source_type": "inferred",
                        "evidence": [f"{c.get('file')}:{c.get('line')}"],
                    })
            kg.upsert_edge(pid, c["caller"], dst, "calls", [f"{c.get('file')}:{c.get('line')}"])
            if emit:
                emit("edge", {"src": c["caller"], "dst": dst, "type": "calls"})
        for im in facts.imports:
            kg.upsert_edge(pid, f"{im['file']}::<module>", f"<ext>::{im['module']}", "depends_on", [f"{im['file']}:{im.get('line')}"])

        # 参与流程的步骤映射（供 Hypothesizer 使用）
        implemented_steps: set = set()
        for n in kg.get_nodes(pid):
            mp = ontology.map_symbol(n["name"], n.get("file", ""))
            for fl, steps in mp["steps"].items():
                implemented_steps.update(steps)
                kg.upsert_edge(pid, n["id"], f"flow::{fl}", "participates_in", [f"{n.get('file')}:{n.get('line')}"])
        return {"name_to_ids": name_to_ids, "implemented_steps": implemented_steps}


class HypothesizerAgent:
    """Hypothesize：由本体推导流程/规则/需求（语义归纳，附证据）。"""

    def run(self, kg: KnowledgeGraph, pid: str, ontology: Ontology, llm,
            implemented_steps: set, state_transitions: list, emit: Optional[Callable[[str, dict], None]] = None) -> dict:
        flows_out, rules_out, reqs_out = [], [], []
        constraint_checks = verification_mod.check_constraints(ontology, state_transitions)

        for fl in ontology.flows():
            sat = [s for s in fl.get("steps", []) if s in implemented_steps]
            conf = llm.assess_confidence(len(sat), len(fl.get("steps", [])) or 1)
            ev = [f"flow::{fl['name']}"]
            flow_rec = {
                "id": f"flow::{fl['name']}", "name": fl["name"], "desc": fl.get("desc"),
                "entry": fl.get("entry"), "steps": fl.get("steps", []),
                "satisfied_steps": sat, "confidence": conf, "evidence": ev,
                "business_goal": fl.get("business_goal"),
                "failure_paths": fl.get("failure_paths", []),
                "tests": fl.get("tests", []),
            }
            kg.upsert_flow(pid, flow_rec)
            kg.upsert_node(pid, {
                "id": f"flow::{fl['name']}", "kind": "flow", "name": fl["name"],
                "file": "", "line": 0, "end_line": 0, "doc": fl.get("desc", ""),
                "confidence": conf, "source_type": "inferred", "evidence": ev,
            })
            flows_out.append(flow_rec)
            if emit:
                emit("flow", {"name": fl["name"], "confidence": conf, "satisfied": sat})

        for r in ontology.rules():
            chk = constraint_checks.get(r["id"], {"violated": False, "checkable": False, "method": "declared", "evidence": []})
            rec = {"id": r["id"], "desc": r.get("desc"), "severity": r.get("severity", "medium"),
                   "allow": r.get("allow", []), "forbid": r.get("forbid", []),
                   "violated": int(chk["violated"]), "checkable": int(chk["checkable"]),
                   "method": chk["method"], "evidence": chk["evidence"]}
            kg.upsert_rule(pid, rec)
            rules_out.append(rec)
            if emit:
                emit("rule", {"id": r["id"], "severity": r.get("severity"), "violated": bool(chk["violated"])})

        for rq in ontology.requirements():
            rec = {"id": rq["id"], "text": rq.get("text"), "satisfied_by": rq.get("satisfied_by", []),
                   "status": "unknown", "evidence": []}
            kg.upsert_requirement(pid, rec)
            reqs_out.append(rec)
        return {"flows": flows_out, "rules": rules_out, "reqs": reqs_out}


class VerifierAgent:
    """Verify：四真相校验（缺口/漂移/意图符合度）。"""

    def run(self, kg: KnowledgeGraph, pid: str, ontology: Ontology,
            emit: Optional[Callable[[str, dict], None]] = None) -> dict:
        verification = verification_mod.verify(kg, pid, ontology)
        for rs in verification["semantic_vs_intent"]["requirements"]:
            kg.upsert_requirement(pid, {
                "id": rs["id"], "text": rs["text"], "satisfied_by": rs["satisfied_by"],
                "status": rs["status"], "evidence": rs["evidence"],
            })
        if emit:
            emit("verification", verification["summary"])
        return verification


class ImpactAgent:
    """Impact：（增量）三圈影响分析 + 风险分。"""

    def run(self, kg: KnowledgeGraph, pid: str, ontology: Ontology, changed_names: list[str]) -> dict:
        return impact_mod.analyze_impact(kg, pid, ontology, changed_names)
