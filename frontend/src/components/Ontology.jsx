import React, { useState } from "react";
import { api } from "../api.js";

// Ontology Review 标签页（design-v2 #9：本体候选生成 -> 人工 Review 固化）
// 展示由代码事实启发式生成的实体/流程/规则/状态机候选，供用户确认。
export default function Ontology({ project }) {
  const [suggestions, setSuggestions] = useState(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState("");
  const [confirmed, setConfirmed] = useState([]);

  async function onSuggest() {
    if (!project?.summary) return;
    // 用该项目的仓库路径触发候选生成
    const repo = project.repo_path;
    if (!repo) {
      setErr("该项目缺少 repo_path，无法生成候选");
      return;
    }
    setLoading(true);
    setErr("");
    try {
      const s = await api.ontologySuggest(repo);
      setSuggestions(s);
    } catch (e) {
      setErr(e.message);
    } finally {
      setLoading(false);
    }
  }

  function confirm(item, type) {
    setConfirmed((c) => [...c, { ...item, type }]);
  }

  return (
    <div className="ontology">
      <div className="section-head">
        <h3>本体候选生成 / Ontology Review</h3>
        <button onClick={onSuggest} disabled={loading}>
          {loading ? "生成中…" : "从代码生成候选"}
        </button>
      </div>
      <p className="hint">
        design-v2 #9：本体可由 AI（此处为确定性启发式）辅助产生候选概念，再经人工确认固化到
        domain.yaml。候选基于代码事实（evidence_level=L1），可解释、可审计。
      </p>

      {err && <div className="err">⚠ {err}</div>}

      {suggestions && (
        <div className="onto-cards">
          <OntoGroup
            title="实体候选（Entity Candidates）"
            items={suggestions.entities}
            getKey={(x) => x.name}
            render={(x) => (
              <>
                <b>{x.name}</b>
                <span className="ev">@{x.evidence}</span>
                <p className="reason">{x.reason}</p>
              </>
            )}
            onConfirm={(x) => confirm(x, "entity")}
            confirmed={confirmed}
          />
          <OntoGroup
            title="流程候选（Flow Candidates）"
            items={suggestions.flows}
            getKey={(x) => x.name}
            render={(x) => (
              <>
                <b>{x.name}</b>
                <span className="ev">fan_in={x.fan_in} fan_out={x.fan_out}</span>
                <p className="reason">{x.reason}</p>
                <p className="steps">建议步骤：{x.suggested_steps.join(", ")}</p>
              </>
            )}
            onConfirm={(x) => confirm(x, "flow")}
            confirmed={confirmed}
          />
          <OntoGroup
            title="规则候选（Rule Candidates）"
            items={suggestions.rules}
            getKey={(x) => x.id}
            render={(x) => (
              <>
                <b>{x.id}</b>
                <span className="ev">severity={x.severity}</span>
                <p className="reason">{x.desc}</p>
              </>
            )}
            onConfirm={(x) => confirm(x, "rule")}
            confirmed={confirmed}
          />
          <OntoGroup
            title="状态机不变量候选（State Machine）"
            items={suggestions.state_machines}
            getKey={(x) => x.transition}
            render={(x) => (
              <>
                <b>{x.transition}</b>
                <span className="ev">@{x.evidence}</span>
                <p className="reason">{x.reason}</p>
              </>
            )}
            onConfirm={(x) => confirm(x, "state_machine")}
            confirmed={confirmed}
          />
        </div>
      )}

      {confirmed.length > 0 && (
        <div className="confirmed">
          <h4>已确认候选（{confirmed.length}）</h4>
          <ol>
            {confirmed.map((c, i) => (
              <li key={i}>
                [{c.type}] {c.name || c.id || c.transition}
              </li>
            ))}
          </ol>
          <p className="hint">
            提示：将以上候选写入 <code>ontology/domain.yaml</code> 对应字段（entities / flows / rules），
            下次 SCAN 即纳入心智模型。本 MVP 提供候选与确认 UI，固化编辑由用户在 YAML 中完成以保证可控性。
          </p>
        </div>
      )}
    </div>
  );
}

function OntoGroup({ title, items, getKey, render, onConfirm, confirmed }) {
  if (!items || items.length === 0) return null;
  const done = new Set(confirmed.map(getKey));
  return (
    <div className="onto-group">
      <h4>{title}（{items.length}）</h4>
      {items.map((x) => {
        const k = getKey(x);
        const isDone = done.has(k);
        return (
          <div className="onto-item" key={k}>
            <div className="onto-body">{render(x)}</div>
            <button className="mini" disabled={isDone} onClick={() => onConfirm(x)}>
              {isDone ? "已确认" : "确认"}
            </button>
          </div>
        );
      })}
    </div>
  );
}
