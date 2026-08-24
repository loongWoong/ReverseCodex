"""
ontology.py — 双层本体层（design-v2 核心）

Ontology 是"认知框架"：告诉系统用什么概念理解项目。
- core.yaml   : 通用软件本体（稳定）
- domain.yaml : 项目领域本体（由项目推导，可被 LLM 辅助生成 + 人工确认）

本模块负责：
1. 加载两层本体（JSON 兼容 YAML，无 PyYAML 依赖）
2. 提供 概念/关系/规则/需求 查询
3. 关键能力：代码符号 -> 领域概念 的语义映射（本体与代码建立映射，
   使"代码变更"能沿 函数->组件->能力->流程->规则->需求 传播）
"""
from __future__ import annotations

import json
import os
import re
import hashlib
from dataclasses import dataclass, field
from typing import Any, Optional


def _load_yaml(path: str) -> dict:
    """加载 JSON 兼容的 YAML（优先 json.loads；失败则极简 YAML 解析）。"""
    with open(path, "r", encoding="utf-8") as fh:
        text = fh.read()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return _mini_yaml(text)


def _mini_yaml(text: str) -> dict:
    """极简 YAML 解析：支持本仓库本体用到的 缩进映射 / 列表 / 标量 / 注释。"""
    lines = []
    for raw in text.splitlines():
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        lines.append((indent, raw.strip()))
    pos = [0]

    def parse_map(indent):
        d: dict = {}
        while pos[0] < len(lines):
            ind, content = lines[pos[0]]
            if ind != indent or content.startswith("- "):
                break
            key, _, val = content.partition(":")
            key, val = key.strip(), val.strip()
            pos[0] += 1
            if val == "":
                if pos[0] < len(lines) and lines[pos[0]][0] > indent:
                    ci = lines[pos[0]][0]
                    d[key] = parse_list(ci) if lines[pos[0]][1].startswith("- ") else parse_map(ci)
                else:
                    d[key] = None
            else:
                d[key] = _scalar(val)
        return d

    def parse_list(indent):
        lst: list = []
        while pos[0] < len(lines):
            ind, content = lines[pos[0]]
            if ind != indent or not content.startswith("- "):
                break
            item = content[2:].strip()
            pos[0] += 1
            if item == "":
                if pos[0] < len(lines) and lines[pos[0]][0] > indent:
                    ci = lines[pos[0]][0]
                    lst.append(parse_list(ci) if lines[pos[0]][1].startswith("- ") else parse_map(ci))
                else:
                    lst.append(None)
            elif ":" in item and not item.startswith("[") and not item.startswith('"'):
                m: dict = {}
                k, _, v = item.partition(":")
                k, v = k.strip(), v.strip()
                if v == "":
                    if pos[0] < len(lines) and lines[pos[0]][0] > indent:
                        ci = lines[pos[0]][0]
                        m[k] = parse_list(ci) if lines[pos[0]][1].startswith("- ") else parse_map(ci)
                    else:
                        m[k] = None
                else:
                    m[k] = _scalar(v)
                key_indent = indent + 2
                while pos[0] < len(lines) and lines[pos[0]][0] == key_indent and not lines[pos[0]][1].startswith("- "):
                    ind2, c2 = lines[pos[0]]
                    k2, _, v2 = c2.partition(":")
                    k2, v2 = k2.strip(), v2.strip()
                    pos[0] += 1
                    if v2 == "":
                        if pos[0] < len(lines) and lines[pos[0]][0] > key_indent:
                            ci2 = lines[pos[0]][0]
                            m[k2] = parse_list(ci2) if lines[pos[0]][1].startswith("- ") else parse_map(ci2)
                        else:
                            m[k2] = None
                    else:
                        m[k2] = _scalar(v2)
                lst.append(m)
            else:
                lst.append(_scalar(item))
        return lst

    if not lines:
        return {}
    return parse_map(0) if not lines[0][1].startswith("- ") else {"_root": parse_list(0)}


def _scalar(v: str) -> Any:
    if v == "":
        return ""
    if (v.startswith("[") and v.endswith("]")):
        inner = v[1:-1].strip()
        return [x.strip().strip('"').strip("'") for x in inner.split(",") if x.strip()] if inner else []
    if v.lower() in ("true", "false"):
        return v.lower() == "true"
    if v.startswith('"') or v.startswith("'"):
        return v[1:-1]
    return v


@dataclass
class Ontology:
    core: dict = field(default_factory=dict)
    domain: dict = field(default_factory=dict)

    @classmethod
    def load(cls, core_path: str, domain_path: Optional[str] = None) -> "Ontology":
        core = _load_yaml(core_path) if os.path.exists(core_path) else {}
        domain = _load_yaml(domain_path) if domain_path and os.path.exists(domain_path) else {}
        return cls(core=core, domain=domain)

    # ---- 概念 / 关系 ----
    def concept_names(self) -> list[str]:
        return [c["name"] for c in self.core.get("concepts", [])]

    def relation_names(self) -> list[str]:
        return [r["name"] for r in self.core.get("relations", [])]

    # ---- 领域实体 / 流程 / 规则 / 需求 ----
    def entities(self) -> list[dict]:
        return self.domain.get("entities", [])

    def flows(self) -> list[dict]:
        return self.domain.get("flows", [])

    def rules(self) -> list[dict]:
        return self.domain.get("rules", [])

    def requirements(self) -> list[dict]:
        return self.domain.get("requirements", [])

    # ---- 语义映射：代码符号 -> 领域概念 ----
    def _tokens(self, name: str) -> set[str]:
        # 驼峰/下划线切分
        s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
        s = re.sub(r"[_\-\.]", " ", s)
        return {t.lower() for t in s.split() if t}

    def _snake(self, name: str) -> str:
        return "_".join(self._tokens(name))

    def map_symbol(self, symbol_name: str, file: str = "") -> dict:
        """
        把一个代码符号映射到领域本体概念。
        返回 {entities:[], flows:[], rules:[], matched_steps:{flow:step}}。
        匹配策略（确定性、可解释、带证据）：
        - 步骤 : snake_case 子串匹配（步骤名出现在符号名中，或反之），避免 "validate_refund" 误满足 "validate_window"
        - 实体 : token 交集（驼峰/下划线切分）
        - 规则 : token 交集（id/desc）
        """
        toks = self._tokens(symbol_name)
        sym_snake = self._snake(symbol_name)
        file_toks = self._tokens(os.path.basename(file))

        entities, flows, rules, steps = [], [], [], {}
        # 实体
        for e in self.entities():
            et = self._tokens(e["name"])
            if toks & et or (et and et <= (toks | file_toks)):
                entities.append(e["name"])
        # 流程（按步骤名 snake_case 子串匹配）
        for fl in self.flows():
            hit_steps = []
            for step in fl.get("steps", []):
                step_snake = self._snake(step)
                if step_snake and (step_snake in sym_snake or sym_snake in step_snake):
                    hit_steps.append(step)
            if hit_steps:
                flows.append(fl["name"])
                steps[fl["name"]] = hit_steps
            # 入口路由命中
            entry = fl.get("entry", "")
            if entry and entry.lower() in (file.lower() + " " + symbol_name.lower()):
                if fl["name"] not in flows:
                    flows.append(fl["name"])
        # 规则（按 id/desc 关键字）
        for r in self.rules():
            rt = self._tokens(r.get("id", "")) | self._tokens(r.get("desc", ""))
            if rt and (rt & toks):
                rules.append(r["id"])
        return {"entities": entities, "flows": flows, "rules": rules, "steps": steps}

    def concept_types(self) -> list[str]:
        """通用本体概念类型（用于知识图谱节点归类）。"""
        return self.concept_names()

    def version_hash(self) -> str:
        """本体内容指纹：本体变更时哈希变化（用于认知差异检测 / 本体版本化）。"""
        payload = json.dumps({"core": self.core, "domain": self.domain}, sort_keys=True, ensure_ascii=False)
        return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]

    def version(self) -> int:
        return int(self.domain.get("version", 1))
