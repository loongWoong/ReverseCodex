"""
app.py — ReverseCodex 分析引擎 HTTP 服务（纯 stdlib，无第三方依赖）

参考 codex_protocol：UI 通过 REST 发送 Op（scan / analyze_diff / set_intent / query_graph / verify），
引擎返回 AnalysisResult / Event 流。这里用 JSON 响应体承载。

路由：
  GET  /api/health
  GET  /api/projects
  GET  /api/browse?path=...           -> 目录浏览/校验（父级 + 子目录 + 可读性），供文件夹选择器使用
  POST /api/scan                      {repo_path, project_name?}  -> 全量构建心智模型
  POST /api/resolve_dir               {rel_paths:[...]}           -> 由浏览器相对路径还原真实绝对路径（webkitdirectory 补丁）
  GET  /api/projects/<pid>            -> 完整状态
  GET  /api/projects/<pid>/map        -> 节点 + 边（图）
  GET  /api/projects/<pid>/flows
  GET  /api/projects/<pid>/rules
  GET  /api/projects/<pid>/verification
  GET  /api/projects/<pid>/impact?symbol=A&symbol=B  -> 三圈影响 + 风险
  POST /api/projects/<pid>/intent     {requirements:[...]}  -> 写入意图模型
  POST /api/tools                     {name, project_id?, repo_path?, args?} -> 调查工具

运行： python backend/app.py   (默认 :8000)
"""
from __future__ import annotations

import json
import os
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# 让 `python backend/app.py` 能 import core 包
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from core import KnowledgeGraph, Ontology, Analyzer
from core import tools as tools_mod
from core import verification as vmod

ROOT = os.path.dirname(HERE)
DB_PATH = os.path.join(HERE, "reversecodex.db")
CORE_ONTO = os.path.join(ROOT, "ontology", "core.yaml")
DOMAIN_ONTO = os.path.join(ROOT, "ontology", "domain.yaml")

kg = KnowledgeGraph(DB_PATH)
ontology = Ontology.load(CORE_ONTO, DOMAIN_ONTO)
analyzer = Analyzer(kg, ontology)


# SQLite 连接不能跨线程：每个线程持有独立连接（ThreadingHTTPServer 多线程处理请求）。
_local = threading.local()


def engine():
    """返回当前线程专属的 (analyzer, kg)。"""
    if not hasattr(_local, "kg"):
        _local.kg = KnowledgeGraph(DB_PATH)
        _local.analyzer = Analyzer(_local.kg, ontology)
    return _local.analyzer, _local.kg


def _send(handler, status: int, obj: dict, cors: bool = True):
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    if cors:
        handler.send_header("Access-Control-Allow-Origin", "*")
        handler.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        handler.send_header("Access-Control-Allow-Headers", "Content-Type")
    handler.end_headers()
    handler.wfile.write(body)


def _read_json(handler) -> dict:
    length = int(handler.headers.get("Content-Length", 0) or 0)
    if not length:
        return {}
    raw = handler.rfile.read(length)
    try:
        return json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError:
        return {}


def _send_text(handler, text: str, cors: bool = True):
    body = text.encode("utf-8")
    handler.send_response(200)
    handler.send_header("Content-Type", "text/markdown; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    if cors:
        handler.send_header("Access-Control-Allow-Origin", "*")
    handler.end_headers()
    handler.wfile.write(body)


def _pid_of_path(repo_path: str) -> str:
    import hashlib
    return "p_" + hashlib.sha1(os.path.abspath(repo_path).encode()).hexdigest()[:12]


def _browse(path: str) -> dict:
    """列出目录内容，供前端文件夹选择器的导航/校验使用。

    返回：
      path        实际解析后的绝对路径
      parent      父目录（根目录时为 null）
      name        当前目录名
      exists      路径是否存在
      is_dir      是否为目录
      readable    是否可读
      dirs        直接子目录名（按名称排序，不含隐藏项）
    仅暴露目录，不列出文件，避免泄露过大仓库的文件清单。
    """
    p = os.path.abspath(path or os.sep) if path else os.path.abspath(os.sep)
    info = {
        "path": p,
        "parent": os.path.dirname(p) if os.path.dirname(p) != p else None,
        "name": os.path.basename(p) or p,
        "exists": os.path.exists(p),
        "is_dir": os.path.isdir(p),
        "readable": os.path.isdir(p) and os.access(p, os.R_OK | os.X_OK),
        "dirs": [],
    }
    if info["readable"]:
        try:
            entries = sorted(
                e for e in os.listdir(p)
                if not e.startswith(".")
                and os.path.isdir(os.path.join(p, e))
            )
            info["dirs"] = entries
        except OSError:
            info["readable"] = False
    return info


def _candidate_roots() -> list:
    """浏览器只能拿到相对路径，后端需在真实文件系统上还原绝对路径。
    这里枚举一组常见根目录作为搜索起点。"""
    roots = []
    cwd = os.getcwd()
    home = os.path.expanduser("~")
    for r in (cwd, home, "/", os.path.dirname(ROOT)):
        r = os.path.realpath(r)
        if r not in roots:
            roots.append(r)
    # 逐级向上添加 cwd 的祖先目录，覆盖深层路径
    cur = cwd
    for _ in range(8):
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        if parent not in roots:
            roots.append(parent)
        cur = parent
    return roots


def _resolve_dir(rel_paths: list) -> dict:
    """根据浏览器 `webkitdirectory` 给的相对路径集合，在后端真实文件系统上
    还原出被选中的文件夹的绝对路径。

    浏览器出于安全限制只暴露相对路径（如 "Zen-Chan.py/src/app.py"），
    不含绝对前缀。这里取所有相对路径的第一段目录名，在候选根中搜索真实位置。
    返回 { resolved, candidates:[...], method, error }。
    """
    rel_paths = [p for p in (rel_paths or []) if p]
    if not rel_paths:
        return {"resolved": None, "candidates": [], "method": None, "error": "no relative paths provided"}
    # 全部相对路径的公共第一段目录名（即被选中的根目录名）
    first_segments = sorted({p.split("/", 1)[0] for p in rel_paths if "/" in p})
    if not first_segments:
        return {"resolved": None, "candidates": [], "method": None, "error": "paths have no directory component"}
    candidates = []
    for seg in first_segments:
        for root in _candidate_roots():
            cand = os.path.realpath(os.path.join(root, seg))
            if os.path.isdir(cand) and cand not in candidates:
                candidates.append(cand)
    if candidates:
        # 优先选包含最多相对路径的那个（最具体的匹配）
        def score(c):
            cnt = sum(1 for p in rel_paths if p.startswith(seg + "/") or p == seg)
            return cnt
        best = max(candidates, key=lambda c: score(c))
        return {"resolved": best, "candidates": candidates, "method": "filesystem-search", "error": None}
    return {"resolved": None, "candidates": [], "method": None, "error": "could not locate directory on server filesystem"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # 静默默认日志
        pass

    def do_OPTIONS(self):
        _send(self, 204, {})

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        analyzer, kg = engine()
        try:
            if path == "/api/health":
                return _send(self, 200, {"ok": True, "data": {"status": "up", "projects": len(kg.list_projects())}})
            if path == "/api/browse":
                bp = qs.get("path", [""])[0]
                return _send(self, 200, {"ok": True, "data": _browse(bp)})
            if path == "/api/projects":
                return _send(self, 200, {"ok": True, "data": kg.list_projects()})

            # /api/projects/<pid>[/sub]
            parts = [p for p in path.split("/") if p]
            if len(parts) >= 3 and parts[0] == "api" and parts[1] == "projects":
                pid = parts[2]
                proj = kg.get_project(pid)
                if not proj:
                    return _send(self, 404, {"ok": False, "error": "project not found"})
                sub = parts[3] if len(parts) >= 4 else None
                if sub is None:
                    data = {
                        "project": proj,
                        "summary": proj["summary"],
                        "nodes": kg.get_nodes(pid),
                        "edges": kg.get_edges(pid),
                        "flows": kg.get_flows(pid),
                        "rules": kg.get_rules(pid),
                        "intents": kg.get_requirements(pid),
                        "verification": vmod.verify(kg, pid, ontology),
                    }
                    return _send(self, 200, {"ok": True, "data": data})
                if sub == "map":
                    return _send(self, 200, {"ok": True, "data": {"nodes": kg.get_nodes(pid), "edges": kg.get_edges(pid)}})
                if sub == "flows":
                    return _send(self, 200, {"ok": True, "data": kg.get_flows(pid)})
                if sub == "rules":
                    return _send(self, 200, {"ok": True, "data": kg.get_rules(pid)})
                if sub == "verification":
                    return _send(self, 200, {"ok": True, "data": vmod.verify(kg, pid, ontology)})
                if sub == "sync":
                    last = kg.get_last_run(pid, "sync")
                    if not last:
                        return _send(self, 404, {"ok": False, "error": "no sync yet; run POST /sync first"})
                    return _send(self, 200, {"ok": True, "data": last["result"]})
                if sub == "context":
                    md = analyzer.export_context_md(pid)
                    return _send_text(self, md)
                if sub == "impact":
                    symbols = qs.get("symbol", [])
                    if not symbols:
                        return _send(self, 400, {"ok": False, "error": "provide ?symbol=A&symbol=B"})
                    impact = analyzer.analyze_diff(pid, symbols)
                    return _send(self, 200, {"ok": True, "data": impact})
                return _send(self, 404, {"ok": False, "error": "unknown subpath"})

            return _send(self, 404, {"ok": False, "error": "not found"})
        except Exception as e:  # noqa
            return _send(self, 500, {"ok": False, "error": str(e)})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        body = _read_json(self)
        analyzer, kg = engine()
        try:
            if path == "/api/resolve_dir":
                # 浏览器 webkitdirectory 只暴露相对路径，后端在真实文件系统上还原绝对路径
                res = _resolve_dir(body.get("rel_paths", []))
                return _send(self, 200, {"ok": True, "data": res})

            if path == "/api/scan":
                repo = body.get("repo_path")
                if not repo or not os.path.isdir(repo):
                    return _send(self, 400, {"ok": False, "error": "repo_path missing or not a directory"})
                result = analyzer.scan(repo, body.get("project_name"))
                return _send(self, 200, {"ok": True, "data": result.to_dict()})

            if path == "/api/ontology/suggest":
                # 本体候选生成（design-v2 #9：Candidate -> Review）
                repo = body.get("repo_path")
                if not repo or not os.path.isdir(repo):
                    return _send(self, 400, {"ok": False, "error": "repo_path missing or not a directory"})
                out = analyzer.suggest_ontology(repo)
                return _send(self, 200, {"ok": True, "data": out})

            if path == "/api/tools":
                name = body.get("name")
                if not name:
                    return _send(self, 400, {"ok": False, "error": "tool name required"})
                out = tools_mod.run_tool(
                    name, kg=kg, project_id=body.get("project_id"),
                    repo_path=body.get("repo_path"), **body.get("args", {}),
                )
                return _send(self, 200, {"ok": True, "data": out})

            parts = [p for p in path.split("/") if p]
            if len(parts) >= 4 and parts[0] == "api" and parts[1] == "projects":
                pid = parts[2]
                sub = parts[3]
                if sub == "intent":
                    reqs = body.get("requirements", [])
                    for r in reqs:
                        kg.upsert_requirement(pid, r)
                    # 重新校验
                    ver = vmod.verify(kg, pid, ontology)
                    # 回写状态
                    for rs in ver["semantic_vs_intent"]["requirements"]:
                        kg.upsert_requirement(pid, {
                            "id": rs["id"], "text": rs["text"], "satisfied_by": rs["satisfied_by"],
                            "status": rs["status"], "evidence": rs["evidence"],
                        })
                    return _send(self, 200, {"ok": True, "data": kg.get_requirements(pid)})
                if sub == "sync":
                    # 增量自动同步：代码变更 -> 重建心智模型 -> 认知差异（design-v1 增量智能 + G1）
                    base = body.get("base")
                    head = body.get("head", "HEAD")
                    out = analyzer.sync(pid, base=base, head=head)
                    return _send(self, 200, {"ok": True, "data": out})
                return _send(self, 404, {"ok": False, "error": "unknown subpath"})

            return _send(self, 404, {"ok": False, "error": "not found"})
        except Exception as e:  # noqa
            return _send(self, 500, {"ok": False, "error": str(e)})


def main():
    port = int(os.environ.get("PORT", "8000"))
    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"ReverseCodex engine listening on http://localhost:{port}")
    print(f"  DB     : {DB_PATH}")
    print(f"  Ontology: core.yaml + domain.yaml")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        srv.shutdown()


if __name__ == "__main__":
    main()
