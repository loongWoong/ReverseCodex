"""
knowledge_graph.py — SQLite 单一存储同时承担"关系数据库 + 图数据库"

要求：数据库和图数据库都用 sqlite。
本模块用一张 SQLite 文件同时提供：
- 关系存储：projects / flows / rules / requirements / intents / analysis_runs
- 图存储  ：nodes 表 + edges 表（图的邻接直接查 edges 表，无需额外引擎）

等价于 Codex 的 state/history/rollout：把"项目心智模型"持久化、可增量更新、可审计。
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from typing import Any, Optional


SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id          TEXT PRIMARY KEY,
    name        TEXT,
    repo_path   TEXT,
    created_at  REAL,
    summary_json TEXT
);

CREATE TABLE IF NOT EXISTS nodes (
    id           TEXT,
    project_id   TEXT,
    kind         TEXT,
    name         TEXT,
    file         TEXT,
    line         INTEGER,
    end_line     INTEGER,
    doc          TEXT,
    evidence_json TEXT,
    confidence   REAL,
    source_type  TEXT,
    updated_at   REAL,
    PRIMARY KEY (id, project_id)
);

CREATE TABLE IF NOT EXISTS edges (
    src          TEXT,
    dst          TEXT,
    type         TEXT,
    project_id   TEXT,
    evidence_json TEXT,
    updated_at   REAL,
    PRIMARY KEY (src, dst, type, project_id)
);

CREATE TABLE IF NOT EXISTS flows (
    id           TEXT,
    project_id   TEXT,
    name         TEXT,
    desc         TEXT,
    entry        TEXT,
    steps_json   TEXT,
    evidence_json TEXT,
    confidence   REAL,
    satisfied_steps_json TEXT,
    meta_json    TEXT,
    PRIMARY KEY (id, project_id)
);

CREATE TABLE IF NOT EXISTS rules (
    id           TEXT,
    project_id   TEXT,
    desc         TEXT,
    severity     TEXT,
    allow_json   TEXT,
    forbid_json  TEXT,
    violated     INTEGER,
    checkable    INTEGER,
    method       TEXT,
    evidence_json TEXT,
    PRIMARY KEY (id, project_id)
);

CREATE TABLE IF NOT EXISTS requirements (
    id           TEXT,
    project_id   TEXT,
    text         TEXT,
    satisfied_by_json TEXT,
    status       TEXT,
    evidence_json TEXT,
    PRIMARY KEY (id, project_id)
);

CREATE TABLE IF NOT EXISTS analysis_runs (
    id           TEXT PRIMARY KEY,
    project_id   TEXT,
    kind         TEXT,
    created_at   REAL,
    result_json  TEXT
);

CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src, project_id);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst, project_id);
CREATE INDEX IF NOT EXISTS idx_nodes_proj ON nodes(project_id);
"""


class KnowledgeGraph:
    def __init__(self, db_path: str):
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    def _migrate(self):
        """向前兼容：为已存在的库补充新增列。"""
        cols = {r[1] for r in self.conn.execute("PRAGMA table_info(rules)")}
        if "checkable" not in cols:
            self.conn.execute("ALTER TABLE rules ADD COLUMN checkable INTEGER")
        if "method" not in cols:
            self.conn.execute("ALTER TABLE rules ADD COLUMN method TEXT")
        fcols = {r[1] for r in self.conn.execute("PRAGMA table_info(flows)")}
        if "meta_json" not in fcols:
            self.conn.execute("ALTER TABLE flows ADD COLUMN meta_json TEXT")

    # ---- 通用 ----
    def _now(self) -> float:
        return time.time()

    def close(self):
        self.conn.close()

    # ---- project ----
    def upsert_project(self, pid: str, name: str, repo_path: str, summary: dict) -> None:
        self.conn.execute(
            "INSERT INTO projects(id,name,repo_path,created_at,summary_json) "
            "VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
            "name=excluded.name, repo_path=excluded.repo_path, summary_json=excluded.summary_json",
            (pid, name, repo_path, self._now(), json.dumps(summary, ensure_ascii=False)),
        )
        self.conn.commit()

    def get_project(self, pid: str) -> Optional[dict]:
        row = self.conn.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["summary"] = json.loads(d.pop("summary_json") or "{}")
        return d

    def list_projects(self) -> list[dict]:
        rows = self.conn.execute("SELECT id,name,repo_path,created_at FROM projects ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    # ---- nodes / edges（图） ----
    def upsert_node(self, project_id: str, node: dict) -> None:
        self.conn.execute(
            "INSERT INTO nodes(id,project_id,kind,name,file,line,end_line,doc,evidence_json,confidence,source_type,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id,project_id) DO UPDATE SET "
            "kind=excluded.kind,name=excluded.name,file=excluded.file,line=excluded.line,"
            "end_line=excluded.end_line,doc=excluded.doc,evidence_json=excluded.evidence_json,"
            "confidence=excluded.confidence,source_type=excluded.source_type,updated_at=excluded.updated_at",
            (
                node["id"], project_id, node.get("kind"), node.get("name"), node.get("file"),
                node.get("line", 0), node.get("end_line", 0), node.get("doc", ""),
                json.dumps(node.get("evidence", []), ensure_ascii=False),
                node.get("confidence", 1.0), node.get("source_type", "fact"), self._now(),
            ),
        )

    def upsert_edge(self, project_id: str, src: str, dst: str, etype: str, evidence: list) -> None:
        self.conn.execute(
            "INSERT INTO edges(src,dst,type,project_id,evidence_json,updated_at) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(src,dst,type,project_id) DO UPDATE SET "
            "evidence_json=excluded.evidence_json, updated_at=excluded.updated_at",
            (src, dst, etype, project_id, json.dumps(evidence, ensure_ascii=False), self._now()),
        )

    def get_nodes(self, project_id: str) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM nodes WHERE project_id=?", (project_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["evidence"] = json.loads(d.pop("evidence_json") or "[]")
            out.append(d)
        return out

    def get_edges(self, project_id: str) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM edges WHERE project_id=?", (project_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["evidence"] = json.loads(d.pop("evidence_json") or "[]")
            out.append(d)
        return out

    def neighbors(self, project_id: str, node_id: str, direction: str = "both", etype: Optional[str] = None) -> list[dict]:
        """图邻接查询：callers (incoming) / callees (outgoing) / both。"""
        edges = []
        if direction in ("out", "both"):
            q = "SELECT * FROM edges WHERE src=? AND project_id=?"
            args = [node_id, project_id]
            if etype:
                q += " AND type=?"; args.append(etype)
            for r in self.conn.execute(q, args).fetchall():
                d = dict(r); d["evidence"] = json.loads(d.pop("evidence_json") or "[]"); edges.append(d)
        if direction in ("in", "both"):
            q = "SELECT * FROM edges WHERE dst=? AND project_id=?"
            args = [node_id, project_id]
            if etype:
                q += " AND type=?"; args.append(etype)
            for r in self.conn.execute(q, args).fetchall():
                d = dict(r); d["evidence"] = json.loads(d.pop("evidence_json") or "[]"); edges.append(d)
        return edges

    def clear_project_graph(self, project_id: str) -> None:
        self.conn.execute("DELETE FROM nodes WHERE project_id=?", (project_id,))
        self.conn.execute("DELETE FROM edges WHERE project_id=?", (project_id,))
        self.conn.execute("DELETE FROM flows WHERE project_id=?", (project_id,))
        self.conn.execute("DELETE FROM rules WHERE project_id=?", (project_id,))
        self.conn.execute("DELETE FROM requirements WHERE project_id=?", (project_id,))
        self.conn.commit()

    # ---- flows / rules / requirements ----
    def upsert_flow(self, project_id: str, flow: dict) -> None:
        meta = {
            "business_goal": flow.get("business_goal"),
            "failure_paths": flow.get("failure_paths", []),
            "tests": flow.get("tests", []),
        }
        self.conn.execute(
            "INSERT INTO flows(id,project_id,name,desc,entry,steps_json,evidence_json,confidence,satisfied_steps_json,meta_json) "
            "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id,project_id) DO UPDATE SET "
            "desc=excluded.desc,entry=excluded.entry,steps_json=excluded.steps_json,"
            "evidence_json=excluded.evidence_json,confidence=excluded.confidence,"
            "satisfied_steps_json=excluded.satisfied_steps_json,meta_json=excluded.meta_json",
            (
                flow["id"], project_id, flow.get("name"), flow.get("desc"), flow.get("entry"),
                json.dumps(flow.get("steps", []), ensure_ascii=False),
                json.dumps(flow.get("evidence", []), ensure_ascii=False),
                flow.get("confidence", 0.0),
                json.dumps(flow.get("satisfied_steps", []), ensure_ascii=False),
                json.dumps(meta, ensure_ascii=False),
            ),
        )
        self.conn.commit()

    def upsert_rule(self, project_id: str, rule: dict) -> None:
        self.conn.execute(
            "INSERT INTO rules(id,project_id,desc,severity,allow_json,forbid_json,violated,checkable,method,evidence_json) "
            "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id,project_id) DO UPDATE SET "
            "desc=excluded.desc,severity=excluded.severity,allow_json=excluded.allow_json,"
            "forbid_json=excluded.forbid_json,violated=excluded.violated,checkable=excluded.checkable,"
            "method=excluded.method,evidence_json=excluded.evidence_json",
            (
                rule["id"], project_id, rule.get("desc"), rule.get("severity", "medium"),
                json.dumps(rule.get("allow", []), ensure_ascii=False),
                json.dumps(rule.get("forbid", []), ensure_ascii=False),
                int(rule.get("violated", 0)),
                int(rule.get("checkable", 1)),
                rule.get("method", "declared"),
                json.dumps(rule.get("evidence", []), ensure_ascii=False),
            ),
        )
        self.conn.commit()

    def upsert_requirement(self, project_id: str, req: dict) -> None:
        self.conn.execute(
            "INSERT INTO requirements(id,project_id,text,satisfied_by_json,status,evidence_json) "
            "VALUES(?,?,?,?,?,?) ON CONFLICT(id,project_id) DO UPDATE SET "
            "text=excluded.text,satisfied_by_json=excluded.satisfied_by_json,status=excluded.status,"
            "evidence_json=excluded.evidence_json",
            (
                req["id"], project_id, req.get("text"),
                json.dumps(req.get("satisfied_by", []), ensure_ascii=False),
                req.get("status", "unknown"),
                json.dumps(req.get("evidence", []), ensure_ascii=False),
            ),
        )
        self.conn.commit()

    def get_flows(self, project_id: str) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM flows WHERE project_id=?", (project_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["steps"] = json.loads(d.pop("steps_json") or "[]")
            d["evidence"] = json.loads(d.pop("evidence_json") or "[]")
            d["satisfied_steps"] = json.loads(d.pop("satisfied_steps_json") or "[]")
            _meta = json.loads(d.pop("meta_json") or "{}")
            d["business_goal"] = _meta.get("business_goal")
            d["failure_paths"] = _meta.get("failure_paths", [])
            d["tests"] = _meta.get("tests", [])
            out.append(d)
        return out

    def get_rules(self, project_id: str) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM rules WHERE project_id=?", (project_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["allow"] = json.loads(d.pop("allow_json") or "[]")
            d["forbid"] = json.loads(d.pop("forbid_json") or "[]")
            d["violated"] = bool(d["violated"])
            d["checkable"] = bool(d["checkable"]) if d["checkable"] is not None else True
            d["method"] = d["method"] or "declared"
            d["evidence"] = json.loads(d.pop("evidence_json") or "[]")
            out.append(d)
        return out

    def get_requirements(self, project_id: str) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM requirements WHERE project_id=?", (project_id,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["satisfied_by"] = json.loads(d.pop("satisfied_by_json") or "[]")
            d["evidence"] = json.loads(d.pop("evidence_json") or "[]")
            out.append(d)
        return out

    # ---- runs ----
    def save_run(self, rid: str, project_id: str, kind: str, result: dict) -> None:
        self.conn.execute(
            "INSERT INTO analysis_runs(id,project_id,kind,created_at,result_json) VALUES(?,?,?,?,?)",
            (rid, project_id, kind, self._now(), json.dumps(result, ensure_ascii=False)),
        )
        self.conn.commit()

    def get_last_run(self, project_id: str, kind: str) -> Optional[dict]:
        row = self.conn.execute(
            "SELECT * FROM analysis_runs WHERE project_id=? AND kind=? ORDER BY created_at DESC LIMIT 1",
            (project_id, kind),
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["result"] = json.loads(d.pop("result_json") or "{}")
        return d

    def update_project_meta(self, pid: str, **fields) -> None:
        if not fields:
            return
        proj = self.get_project(pid)
        if not proj:
            return
        summary = dict(proj["summary"])
        summary.update(fields)
        self.conn.execute(
            "UPDATE projects SET summary_json=? WHERE id=?",
            (json.dumps(summary, ensure_ascii=False), pid),
        )
        self.conn.commit()
