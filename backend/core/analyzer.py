"""
analyzer.py — 编排器 / Agent Loop（参考 codex core 的 turn runner）

Codex 的 core 是"单会话串行循环 + 回合采样循环 + 工具运行时"。
ReverseCodex 把一次"理解项目"也做成一个串行 turn：

  Observe  -> 抽取代码事实 (parser)
  Map      -> 事实 -> 知识图谱节点/边 + 本体映射
  Hypothesize -> 由本体推导核心流程/规则/需求（语义归纳，附证据）
  Verify   -> 四真相校验（缺口/漂移/意图符合度）
  Record   -> 持久化到 SQLite（nodes/edges/flows/rules/requirements）
  Impact   -> （增量）三圈影响分析

每个阶段 emit 一个 Event（可流式给前端），等价于 Codex 的 event stream。
"""
from __future__ import annotations

import hashlib
import os
import time
import uuid
from typing import Callable, Optional

from . import parser as parser_mod
from . import impact as impact_mod
from .ontology import Ontology
from .knowledge_graph import KnowledgeGraph
from . import verification as verification_mod
from . import llm as llm_mod
from .agents import (
    ObserverAgent, MapperAgent, HypothesizerAgent, VerifierAgent, ImpactAgent,
)
from protocol import Event, AnalysisResult


def _pid(repo_path: str) -> str:
    return "p_" + hashlib.sha1(os.path.abspath(repo_path).encode()).hexdigest()[:12]


class Analyzer:
    def __init__(self, kg: KnowledgeGraph, ontology: Ontology, llm: Optional[llm_mod.SemanticExtractor] = None):
        self.kg = kg
        self.ontology = ontology
        self.llm = llm or llm_mod.SemanticExtractor()
        # 4 Agent 角色分离（design-v1 第六章 + 评审 #16）：单进程编排，职责解耦
        self.observer = ObserverAgent()
        self.mapper = MapperAgent()
        self.hypothesizer = HypothesizerAgent()
        self.verifier = VerifierAgent()
        self.impactor = ImpactAgent()

    # ---- 全量 SCAN（构建心智模型，由 4 个 Agent 协作完成） ----
    def scan(self, repo_path: str, project_name: Optional[str] = None, emit: Optional[Callable[[Event], None]] = None) -> AnalysisResult:
        repo_path = os.path.abspath(repo_path)
        pid = _pid(repo_path)
        name = project_name or os.path.basename(repo_path)
        event_log: list = []

        def _emit(kind: str, payload: dict):
            ev = Event(kind, payload)
            event_log.append(ev.to_dict())
            if emit:
                emit(ev)

        # ---- Step 1: Observe（抽取代码事实） ----
        _emit("stage", {"step": "observe", "msg": f"抽取代码事实: {repo_path}"})
        facts = self.observer.run(repo_path, emit=_emit)

        # ---- Step 2: Map（事实 -> 知识图谱 + 本体映射） ----
        self.kg.clear_project_graph(pid)
        _emit("stage", {"step": "map", "msg": "构建知识图谱（节点/边）"})
        map_res = self.mapper.run(self.kg, pid, self.ontology, facts, emit=_emit)
        implemented_steps = map_res["implemented_steps"]

        # ---- Step 3: Hypothesize（推导流程/规则/需求） ----
        _emit("stage", {"step": "hypothesize", "msg": "由本体推导核心流程/规则/需求"})
        hypo = self.hypothesizer.run(self.kg, pid, self.ontology, self.llm,
                                     implemented_steps, facts.state_transitions, emit=_emit)
        flows_out, rules_out, reqs_out = hypo["flows"], hypo["rules"], hypo["reqs"]

        # ---- Step 4: Verify（四真相校验） ----
        _emit("stage", {"step": "verify", "msg": "四真相校验（缺口/漂移/意图符合度）"})
        verification = self.verifier.run(self.kg, pid, self.ontology, emit=_emit)

        # ---- Record / summary ----
        nodes = self.kg.get_nodes(pid)
        stats = {
            "modules": sum(1 for n in nodes if n["kind"] == "module"),
            "functions": sum(1 for n in nodes if n["kind"] == "function"),
            "classes": sum(1 for n in nodes if n["kind"] == "class"),
            "apis": sum(1 for n in nodes if n["kind"] == "api"),
            "flows": len(flows_out),
            "rules": len(rules_out),
            "requirements": len(reqs_out),
            "high_risk": verification["summary"]["requirements_total"] - verification["summary"]["requirements_satisfied"]
                        + verification["summary"]["drift_total"],
        }
        summary = {
            "stats": stats,
            "intent_coverage_pct": verification["summary"]["intent_coverage_pct"],
            "unmapped_total": verification["summary"]["unmapped_total"],
            "drift_total": verification["summary"]["drift_total"],
            "rules_violated": verification["summary"]["rules_violated"],
            "llm": "heuristic" if not self.llm.enabled else self.llm.model,
            "ontology_version": self.ontology.version(),
            "ontology_hash": self.ontology.version_hash(),
            "last_sync_commit": None,
            "summary_text": self.llm.summarize_project(stats),
        }
        self.kg.upsert_project(pid, name, repo_path, summary)

        result = AnalysisResult(
            project_id=pid, project_name=name, repo_path=repo_path, summary=summary,
            nodes=nodes, edges=self.kg.get_edges(pid), flows=self.kg.get_flows(pid),
            rules=self.kg.get_rules(pid), invariants=rules_out,
            intents=self.kg.get_requirements(pid), verification=verification,
            event_log=event_log,
        )
        self.kg.save_run("run_" + uuid.uuid4().hex[:10], pid, "scan", result.to_dict())
        _emit("verification", verification["summary"])
        _emit("done", {"project_id": pid, "summary": summary})
        return result

    # ---- 增量影响分析（design-v1 第八章 Incremental Intelligence + ImpactAgent） ----
    def analyze_diff(self, project_id: str, changed_names: list[str]) -> dict:
        impact = self.impactor.run(self.kg, project_id, self.ontology, changed_names)
        self.kg.save_run("run_" + uuid.uuid4().hex[:10], project_id, "diff", impact)
        return impact

    # ---- 增量自动同步（design-v1 第八章 Incremental Intelligence + G1） ----
    def _git_changed(self, repo: str, base: Optional[str], head: str) -> Optional[dict]:
        """返回 git base..head 变更文件相对路径列表；非 git 仓库返回 None。"""
        import subprocess
        try:
            out = subprocess.check_output(
                ["git", "-C", repo, "diff", "--name-status", base or "HEAD~1", head],
                text=True, stderr=subprocess.PIPE,
            )
        except (subprocess.CalledProcessError, FileNotFoundError, OSError):
            return None
        files = []
        for line in out.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = line.split("\t")
            files.append(parts[-1])
        return {"changed_files": files, "base": base or "HEAD~1"}

    @staticmethod
    def _git_commit(repo: str) -> Optional[str]:
        """返回当前 HEAD commit 短哈希；非 git 仓库返回 None（本体版本与 git 强绑定）。"""
        import subprocess
        try:
            return subprocess.check_output(
                ["git", "-C", repo, "rev-parse", "--short", "HEAD"],
                text=True, stderr=subprocess.PIPE,
            ).strip() or None
        except (subprocess.CalledProcessError, FileNotFoundError, OSError):
            return None

    def sync(self, project_id: str, base: Optional[str] = None, head: str = "HEAD") -> dict:
        """代码一改，自动重建心智模型并产出认知差异（Cognitive Diff）。"""
        proj = self.kg.get_project(project_id)
        if not proj:
            raise ValueError("project not found")
        repo = proj["repo_path"]

        # 1) 变更前快照（上次 scan 的校验结果）
        prev = self.kg.get_last_run(project_id, "scan")
        before = prev["result"].get("verification") if prev else None

        # 2) 检测变更文件（优先 git；非 git 仓库则退化为全量重扫）
        g = self._git_changed(repo, base or proj["summary"].get("last_sync_commit"), head)
        is_git = g is not None
        changed_files = g["changed_files"] if is_git else []
        resolved_base = g["base"] if is_git else None

        # 3) 全量重新扫描（重建图谱 + 重新校验约束/缺口）
        result = self.scan(repo, proj["name"])
        after = result.verification

        # 4) 变更符号 -> 自动影响分析（不再需要手输符号名）
        if changed_files:
            facts = parser_mod.extract_paths(repo, changed_files)
            changed_names = sorted({s["name"] for s in facts.symbols})
        else:
            changed_names = []
        impact = self.analyze_diff(project_id, changed_names) if changed_names else None

        # 5) 认知差异：before vs after 的心智模型变化
        diff = self._build_cognitive_diff(before, after, changed_files, changed_names, impact)

        # 6) 记录同步点（供下次增量）
        commit = self._git_commit(repo) if is_git else None
        self.kg.update_project_meta(project_id, last_sync_commit=(head if is_git else None))
        self.kg.save_run("run_" + uuid.uuid4().hex[:10], project_id, "sync", {
            "changed_files": changed_files, "is_git": is_git, "base": resolved_base,
            "head": head, "commit": commit, "changed_symbols": changed_names,
            "cognitive_diff": diff, "impact": impact,
        })
        return {
            "changed_files": changed_files, "is_git": is_git,
            "base": resolved_base, "head": head, "commit": commit,
            "changed_symbols": changed_names,
            "cognitive_diff": diff, "impact": impact,
        }

    def _build_cognitive_diff(self, before, after, changed_files, changed_names, impact) -> dict:
        b, a = before or {}, after or {}
        b_reqs = {r["id"]: r for r in b.get("semantic_vs_intent", {}).get("requirements", [])}
        a_reqs = {r["id"]: r for r in a.get("semantic_vs_intent", {}).get("requirements", [])}
        req_changes = []
        for rid in sorted(set(b_reqs) | set(a_reqs)):
            bi, ai = b_reqs.get(rid, {}), a_reqs.get(rid, {})
            bs, as_ = bi.get("status", "-"), ai.get("status", "-")
            if bs != as_:
                req_changes.append({"id": rid, "text": ai.get("text") or bi.get("text"),
                                    "before": bs, "after": as_})

        b_flows, a_flows = b.get("flow_satisfied", {}), a.get("flow_satisfied", {})
        flows_broken, flows_gained = [], []
        for fname in sorted(set(b_flows) | set(a_flows)):
            lost = set(b_flows.get(fname, [])) - set(a_flows.get(fname, []))
            gained = set(a_flows.get(fname, [])) - set(b_flows.get(fname, []))
            if lost:
                flows_broken.append({"flow": fname, "lost_steps": sorted(lost)})
            if gained:
                flows_gained.append({"flow": fname, "gained_steps": sorted(gained)})

        b_rules = {r["id"]: r for r in b.get("constraints", [])}
        a_rules = {r["id"]: r for r in a.get("constraints", [])}
        newly_violated = [rid for rid in a_rules
                          if a_rules[rid].get("violated") and not b_rules.get(rid, {}).get("violated")]

        return {
            "intent_coverage": {
                "before": b.get("summary", {}).get("intent_coverage_pct"),
                "after": a.get("summary", {}).get("intent_coverage_pct"),
            },
            "drift": {
                "before": b.get("summary", {}).get("drift_total"),
                "after": a.get("summary", {}).get("drift_total"),
            },
            "rules_violated": {
                "before": b.get("summary", {}).get("rules_violated", 0),
                "after": a.get("summary", {}).get("rules_violated", 0),
            },
            "requirements_changed": req_changes,
            "flows_broken": flows_broken,
            "flows_gained": flows_gained,
            "rules_newly_violated": newly_violated,
            "changed_files": changed_files,
            "changed_symbols": changed_names,
            "impact_risk": (impact or {}).get("risk"),
        }

    # ---- 导出 PROJECT_CONTEXT.md（design-v1 功能边界/注意事项 交付物，Phase 4） ----
    def export_context_md(self, project_id: str) -> str:
        proj = self.kg.get_project(project_id)
        if not proj:
            raise ValueError("project not found")
        summary = proj["summary"]
        flows = self.kg.get_flows(project_id)
        reqs = self.kg.get_requirements(project_id)
        rules = self.kg.get_rules(project_id)
        ver = verification_mod.verify(self.kg, project_id, self.ontology)
        commit = self._git_commit(proj["repo_path"])

        L = []
        L.append(f"# PROJECT_CONTEXT — {proj['name']}")
        L.append("")
        ver_line = f" · 本体版本 v{summary.get('ontology_version')} · 哈希 `{summary.get('ontology_hash')}`"
        if commit:
            ver_line += f" · 代码 commit `{commit}`"
        L.append(f"> 由 ReverseCodex 反向推导的心智模型{ver_line}")
        L.append("")
        L.append("## 概览")
        s = summary.get("stats", {})
        L.append(f"- 模块 {s.get('modules',0)} · 函数 {s.get('functions',0)} · 类 {s.get('classes',0)} · API {s.get('apis',0)}")
        L.append(f"- 核心流程 {s.get('flows',0)} · 业务规则 {s.get('rules',0)} · 意图需求 {s.get('requirements',0)}")
        L.append(f"- **意图符合度 {summary.get('intent_coverage_pct')}%** · 未映射符号 {summary.get('unmapped_total',0)} · 架构漂移 {summary.get('drift_total',0)} · 约束违反 {summary.get('rules_violated',0)}")
        L.append("")
        L.append("## 核心流程（主流程 + 已满足步骤）")
        for f in flows:
            sat = f.get("satisfied_steps", [])
            total = len(f.get("steps", []))
            L.append(f"- **{f['name']}**（置信度 {f.get('confidence')}）：{sat} / {total} 步骤")
            for st in f.get("steps", []):
                mark = "✅" if st in sat else "⬜"
                L.append(f"    - {mark} {st}")
        L.append("")
        L.append("## 意图/需求符合度")
        for r in reqs:
            mark = {"satisfied": "✅", "gap": "❌", "unverifiable": "❓"}.get(r.get("status"), "❓")
            L.append(f"- {mark} **{r['id']}** {r.get('text')}  ({r.get('status')})")
        L.append("")
        L.append("## 业务规则 / 不变量（功能边界 & 注意事项）")
        for r in rules:
            if r.get("violated"):
                tag = "🚨 违反"
            elif r.get("checkable"):
                tag = "✅ 已校验"
            else:
                tag = "ℹ️ 声明式(需人工)"
            L.append(f"- **{r['id']}** [{tag}] {r.get('desc')}（severity={r.get('severity')}）")
            if r.get("forbid"):
                L.append(f"    - 禁止：{', '.join(r['forbid'])}")
            if r.get("allow"):
                L.append(f"    - 允许：{', '.join(r['allow'])}")
            for ev in r.get("evidence", [])[:3]:
                L.append(f"    - 证据：{ev}")
        L.append("")
        L.append("## 架构漂移 / 循环依赖")
        if ver.get("drift"):
            for d in ver["drift"]:
                L.append(f"- ⚠️ [{d.get('severity')}] {d.get('desc')}  ({d.get('evidence')})")
        else:
            L.append("- 未检测到明显漂移。")
        L.append("")
        L.append("---")
        L.append(f"_生成时间 {time.strftime('%Y-%m-%d %H:%M')} · ReverseCodex 参考 Codex 架构_")
        return "\n".join(L)

    # ---- 本体候选生成（design-v2 #9：本体可由 AI 辅助产生 Candidate→Review） ----
    def suggest_ontology(self, repo_path: str) -> dict:
        """基于代码事实启发式生成本体候选（实体/流程/规则），供人工 Review 后固化。

        策略（确定性、可解释，evidence_level=L1/L2）：
        - 实体候选 : 命名含领域词根的 class（驼峰/下划线切分后含名词性 token）
        - 流程候选 : 调用密集的入口函数 + 其下游函数族（聚成流程步骤）
        - 规则候选 : 检测到状态机转换（from->to）的函数，提示补状态机约束
        - 不变量候选: 含 validate/check/guard 前缀的函数，提示补业务规则
        """
        repo_path = os.path.abspath(repo_path)
        facts = parser_mod.extract(repo_path)

        # 已映射概念（避免重复推荐）
        known_entities = {e["name"] for e in self.ontology.entities()}
        known_rules = {r["id"] for r in self.ontology.rules()}

        # ---- 实体候选：class 名 ----
        entity_candidates = []
        for s in facts.symbols:
            if s["kind"] != "class":
                continue
            name = s["name"]
            if name in known_entities:
                continue
            # 过滤明显基础设施类
            if any(k in name for k in ("Test", "Mock", "Util", "Helper", "Base", "Abstract")):
                continue
            entity_candidates.append({
                "name": name, "evidence": f"{s.get('file')}:{s.get('line')}",
                "reason": "代码中存在同名 class，可能对应领域实体",
            })

        # ---- 流程候选：调用密集入口 + 下游函数族 ----
        callers = {}
        callees = {}
        for c in facts.calls:
            callers.setdefault(c["caller"], set()).add(c["callee"])
            callees.setdefault(c["callee"], set()).add(c["caller"])

        def _short(nid: str) -> str:
            return nid.split("::")[-1]

        flow_candidates = []
        for s in facts.symbols:
            if s["kind"] not in ("function", "api"):
                continue
            nid = s["id"]
            fan_out = len(callers.get(nid, set()))
            fan_in = len(callees.get(nid, set()))
            # 入口特征：被调用多（fan_in 高）或自身调用多（编排者）
            if fan_in >= 1 or fan_out >= 2:
                downstream = sorted({_short(x) for x in callers.get(nid, set())})
                if not downstream:
                    continue
                flow_candidates.append({
                    "name": s["name"],
                    "entry": s.get("file"),
                    "suggested_steps": downstream[:8],
                    "fan_in": fan_in, "fan_out": fan_out,
                    "evidence": f"{s.get('file')}:{s.get('line')}",
                    "reason": "编排型函数，下游子步骤可构成一条核心流程",
                })
        # 按 fan_in+fan_out 降序，取前 6
        flow_candidates.sort(key=lambda x: -(x["fan_in"] + x["fan_out"]))
        flow_candidates = flow_candidates[:6]

        # ---- 规则候选：validate/check/guard 函数 ----
        rule_candidates = []
        for s in facts.symbols:
            nm = s["name"].lower()
            if any(nm.startswith(p) for p in ("validate", "check", "guard", "verify", "ensure")):
                rid = "".join(w.capitalize() for w in s["name"].split("_"))
                if rid in known_rules:
                    continue
                rule_candidates.append({
                    "id": rid,
                    "desc": f"由 {s['name']} 推断的业务规则（需人工确认语义）",
                    "severity": "medium",
                    "evidence": f"{s.get('file')}:{s.get('line')}",
                    "reason": "存在校验/守护型函数，建议固化为显式业务规则",
                })

        # ---- 状态机不变量候选：来自 state_transitions ----
        inv_candidates = []
        seen_pairs = set()
        for t in facts.state_transitions:
            if not t.get("from"):
                continue
            pair = f"{t['from']}->{t['to']}"
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            inv_candidates.append({
                "transition": pair,
                "func": t.get("func"),
                "evidence": f"{t.get('file')}:{t.get('line')}",
                "reason": "检测到状态转换，建议写入状态机约束（allow/forbid）",
            })

        return {
            "repo_path": repo_path,
            "entities": entity_candidates,
            "flows": flow_candidates,
            "rules": rule_candidates,
            "state_machines": inv_candidates,
            "note": "候选由代码事实启发式生成（evidence_level=L1）。可经 Ontology Review 确认后写入 domain.yaml。",
            "llm": "heuristic" if not self.llm.enabled else self.llm.model,
        }
