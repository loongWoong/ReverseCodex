import React, { useState } from "react";
import { api } from "../api.js";

export default function Impact({ pid }) {
  const [symbols, setSymbols] = useState("");
  const [res, setRes] = useState(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState("");

  async function run() {
    const syms = symbols.split(/[,\s]+/).map((s) => s.trim()).filter(Boolean);
    if (!syms.length) {
      setErr("输入至少一个变更的符号名，例如 cancel release close_payment");
      return;
    }
    setLoading(true);
    setErr("");
    try {
      const r = await api.impact(pid, syms);
      setRes(r);
    } catch (e) {
      setErr(e.message);
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="impact">
      <p className="muted">输入本次变更涉及的代码符号（函数/方法名），沿本体关系做"三圈"影响传播（design-v2 第十三章）。</p>
      <div className="impact-input">
        <input
          placeholder="cancel release close_payment"
          value={symbols}
          onChange={(e) => setSymbols(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && run()}
        />
        <button onClick={run} disabled={loading}>{loading ? "分析中…" : "分析影响"}</button>
      </div>
      {err && <div className="err">⚠ {err}</div>}

      {res && (
        <>
          <div className={`risk risk-${res.risk.level}`}>
            风险等级：<b>{res.risk.level.toUpperCase()}</b> · 最高风险分 {res.risk.max_risk_score}/100
          </div>
          <div className="circles">
            <div className="circle">
              <h4>① 代码影响</h4>
              <p>波及符号 {res.circle1_code.affected_symbols} 个</p>
            </div>
            <div className="circle">
              <h4>② 业务影响</h4>
              <p>流程：{res.circle2_business.flows.map((f) => `${f.flow}(${f.matched_steps.join(",")})`).join("、") || "无"}</p>
              <p>规则：{res.circle2_business.rules.join("、") || "无"}</p>
            </div>
            <div className="circle">
              <h4>③ 意图影响</h4>
              <p>需求：{res.circle3_intent.requirements.join("、") || "无"}</p>
            </div>
          </div>

          <div className="card">
            <h3>逐符号风险</h3>
            <table className="risk-table">
              <thead>
                <tr><th>符号</th><th>fan-in</th><th>涉及流程</th><th>涉及规则</th><th>风险分</th></tr>
              </thead>
              <tbody>
                {res.risk.items.map((it) => (
                  <tr key={it.symbol}>
                    <td>{it.symbol}</td>
                    <td>{it.fan_in}</td>
                    <td>{it.flows.join(",") || "-"}</td>
                    <td>{it.rules.join(",") || "-"}</td>
                    <td className={`rs rs-${it.risk_score >= 70 ? "high" : it.risk_score >= 40 ? "mid" : "low"}`}>{it.risk_score}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </div>
  );
}
