"""
protocol.py — ReverseCodex 的协议边界（参考 codex_protocol 的 Op/Event 设计）

Codex 用 `codex_protocol` 的 Op/Event 把"内核 core"与"界面 cli/tui/app-server"彻底解耦：
UI 只发 Op（命令），内核只回 Event（流式结果），二者不直接耦合。

ReverseCodex 沿用同一思想：
- Op   : 前端 -> 分析引擎 的命令（scan / analyze_diff / set_intent / query_graph ...）
- Event: 分析引擎 -> 前端 的流式结果（stage / fact / node / edge / flow / impact / verification ...）

所有消息都是 JSON 可序列化的 dict，通过 REST 响应体或 SSE 流传输。
"""
from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field, asdict
from typing import Any, Optional


# ---------------------------------------------------------------------------
# Op : 前端 -> 引擎
# ---------------------------------------------------------------------------
@dataclass
class Op:
    """一条命令。kind 决定引擎如何处理，payload 携带参数。"""
    kind: str
    payload: dict = field(default_factory=dict)
    op_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    SCAN = "scan"                 # 全量扫描一个仓库路径 -> 构建心智模型
    ANALYZE_DIFF = "analyze_diff" # 给定 base/head ref，做增量影响分析
    SET_INTENT = "set_intent"    # 写入人类意图模型（需求列表）
    QUERY_GRAPH = "query_graph"  # 查询知识图谱
    VERIFY = "verify"            # 触发四真相校验

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Op":
        return cls(kind=d["kind"], payload=d.get("payload", {}), op_id=d.get("op_id", uuid.uuid4().hex[:12]))


# ---------------------------------------------------------------------------
# Event : 引擎 -> 前端（流式）
# ---------------------------------------------------------------------------
STAGE = "stage"           # 阶段进度（agent loop 的每一步）
FACT = "fact"             # 一条代码事实（来自 parser）
NODE = "node"             # 知识图谱节点
EDGE = "edge"             # 知识图谱边
FLOW = "flow"             # 一条核心流程
RULE = "rule"             # 一条规则/不变量
IMPACT = "impact"         # 一次影响分析（三圈）
VERIFICATION = "verification"  # 四真相校验结果
DONE = "done"             # 任务完成
ERROR = "error"           # 出错

EVENT_KINDS = [STAGE, FACT, NODE, EDGE, FLOW, RULE, IMPACT, VERIFICATION, DONE, ERROR]


@dataclass
class Event:
    """引擎向外发出的一条事件。kind 决定 payload 结构。"""
    kind: str
    payload: dict = field(default_factory=dict)
    ts: float = field(default_factory=time.time)
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])

    def to_dict(self) -> dict:
        return {"kind": self.kind, "ts": self.ts, "event_id": self.event_id, "payload": self.payload}

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)


# ---------------------------------------------------------------------------
# 聚合结果（一次分析的完整产物，等价于 Codex 的 "rollout"/state）
# ---------------------------------------------------------------------------
@dataclass
class AnalysisResult:
    project_id: str
    project_name: str
    repo_path: str
    summary: dict = field(default_factory=dict)
    nodes: list = field(default_factory=list)
    edges: list = field(default_factory=list)
    flows: list = field(default_factory=list)
    rules: list = field(default_factory=list)
    invariants: list = field(default_factory=list)
    intents: list = field(default_factory=list)
    verification: dict = field(default_factory=dict)
    event_log: list = field(default_factory=list)
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return asdict(self)


def ok(payload: dict, status: int = 200) -> tuple[int, dict]:
    """构造 REST 成功响应。"""
    return status, {"ok": True, "data": payload}


def fail(message: str, status: int = 400) -> tuple[int, dict]:
    return status, {"ok": False, "error": message}
