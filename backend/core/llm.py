"""
llm.py — 可插拔的语义抽取层（design-v1 第二十章：LLM 是认知压缩器，不是代码库）

原则（design-v1 第五章）：绝不让 LLM 直接当事实来源。
- 事实（symbols/calls）来自 parser，置信度=1.0，evidence_level="fact"
- 语义（流程描述/置信度/摘要）可由 LLM 推断，evidence_level="inferred"，必须附证据

默认实现是确定性启发式（无需网络、无需 API key），保证工具开箱即用；
若设置 OPENAI_API_KEY 且 enabled，则调用真实模型做语义归纳（失败自动回退启发式）。
"""
from __future__ import annotations

import os
import json
from typing import Optional


class SemanticExtractor:
    def __init__(self, model: Optional[str] = None):
        self.enabled = bool(os.environ.get("OPENAI_API_KEY")) and (model is not None or os.environ.get("RC_LLM_ENABLED") == "1")
        self.model = model or os.environ.get("OPENAI_MODEL", "gpt-4o-mini")

    # ---- 启发式（默认） ----
    def describe_flow(self, flow: dict, symbol_names: list[str]) -> str:
        steps = flow.get("steps", [])
        if steps:
            return (f"流程「{flow.get('name')}」由以下步骤组成："
                    + "、".join(steps) + f"。已识别代码符号 {len(symbol_names)} 个作为证据。")
        return f"流程「{flow.get('name')}」暂未映射到具体代码步骤。"

    def assess_confidence(self, n_evidence: int, n_expected: int) -> float:
        """置信度 = 已找到证据 / 期望步骤（带饱和）。"""
        if n_expected <= 0:
            return 0.5 if n_evidence > 0 else 0.0
        return round(min(1.0, 0.4 + 0.6 * (n_evidence / n_expected)), 2)

    def summarize_project(self, stats: dict) -> str:
        return (f"项目含 {stats.get('modules',0)} 个模块、{stats.get('functions',0)} 个函数、"
                f"{stats.get('flows',0)} 条核心流程、{stats.get('rules',0)} 条规则；"
                f"高风险区域 {stats.get('high_risk',0)} 个。")

    # ---- 真实 LLM（可选） ----
    def llm_summarize(self, prompt: str) -> Optional[str]:
        if not self.enabled:
            return None
        try:
            import urllib.request
            api_key = os.environ["OPENAI_API_KEY"]
            body = json.dumps({
                "model": self.model, "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.2,
            }).encode()
            req = urllib.request.Request(
                "https://api.openai.com/v1/chat/completions", data=body,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read())
            return data["choices"][0]["message"]["content"].strip()
        except Exception:
            # 任何失败都回退启发式，绝不抛错（证据层级：inferred 可缺失，fact 不可缺）
            return None
