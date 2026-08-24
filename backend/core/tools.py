"""
tools.py — 调查工具运行时（design-v1 第九章/第十章：你的工具不编辑代码，而是"调查代码"）

对应 Codex 的 FunctionTool：把能力注册为可调用工具，由 Agent Loop 调度。
ReverseCodex 的工具都是"只读调查"：get_repo_tree / get_symbol / find_callers /
find_callees / get_git_diff / query_knowledge_graph / set_intent。
"""
from __future__ import annotations

import subprocess
from typing import Callable, Dict, List


class ToolRegistry:
    def __init__(self):
        self._tools: Dict[str, Callable] = {}

    def register(self, name: str):
        def deco(fn: Callable):
            self._tools[name] = fn
            return fn
        return deco

    def names(self) -> List[str]:
        return sorted(self._tools)

    def run(self, tool_name: str, **kwargs):
        if tool_name not in self._tools:
            raise KeyError(f"unknown tool: {tool_name}")
        return self._tools[tool_name](**kwargs)


registry = ToolRegistry()


# ---------------------------------------------------------------------------
# 调查工具实现（均只读）
# ---------------------------------------------------------------------------
@registry.register("get_repo_tree")
def get_repo_tree(kg, project_id: str, **_):
    nodes = kg.get_nodes(project_id)
    files = sorted({n.get("file") for n in nodes if n.get("file")})
    return {"files": files, "symbol_count": len(nodes)}


@registry.register("get_symbol")
def get_symbol(kg, project_id: str, name: str = None, node_id: str = None, **_):
    nodes = kg.get_nodes(project_id)
    if node_id:
        return [n for n in nodes if n["id"] == node_id]
    if name:
        return [n for n in nodes if n["name"] == name]
    return []


@registry.register("find_callers")
def find_callers(kg, project_id: str, name: str, **_):
    nodes = kg.get_nodes(project_id)
    ids = [n["id"] for n in nodes if n["name"] == name]
    out = []
    for i in ids:
        out.extend(kg.neighbors(project_id, i, direction="in", etype="calls"))
    return out


@registry.register("find_callees")
def find_callees(kg, project_id: str, name: str, **_):
    nodes = kg.get_nodes(project_id)
    ids = [n["id"] for n in nodes if n["name"] == name]
    out = []
    for i in ids:
        out.extend(kg.neighbors(project_id, i, direction="out", etype="calls"))
    return out


@registry.register("query_knowledge_graph")
def query_knowledge_graph(kg, project_id: str, kind: str = None, **_):
    nodes = kg.get_nodes(project_id)
    edges = kg.get_edges(project_id)
    if kind:
        nodes = [n for n in nodes if n["kind"] == kind]
    return {"nodes": nodes, "edges": edges}


@registry.register("get_git_diff")
def get_git_diff(repo_path: str, base: str = "HEAD~1", head: str = "HEAD", **_):
    """获取两个 ref 之间变更的文件与符号名（需在仓库目录内执行）。"""
    try:
        files = subprocess.check_output(
            ["git", "-C", repo_path, "diff", "--name-only", base, head],
            text=True, stderr=subprocess.DEVNULL,
        ).splitlines()
    except subprocess.CalledProcessError:
        files = []
    return {"base": base, "head": head, "changed_files": [f for f in files if f.strip()]}


def run_tool(tool_name: str, kg=None, project_id: str = None, repo_path: str = None, **kwargs):
    """统一入口：分派工具。注意 tool_name 不可与某工具的参数同名。"""
    extra = {}
    if kg is not None:
        extra["kg"] = kg
    if project_id is not None:
        extra["project_id"] = project_id
    if repo_path is not None:
        extra["repo_path"] = repo_path
    return registry.run(tool_name, **extra, **kwargs)
