import React from "react";

export default function Flows({ project }) {
  const flows = project.flows || [];
  return (
    <div className="flows">
      <p className="muted">
        核心流程由「领域本体」推导，每个步骤用代码符号作为证据（design-v1 第六章：代码→语义映射）。
      </p>
      {flows.map((f) => {
        const total = f.steps?.length || 0;
        const sat = f.satisfied_steps?.length || 0;
        return (
          <div className="card flow" key={f.id}>
            <div className="flow-head">
              <h3>{f.name}</h3>
              <span className={`badge conf-${Math.round(f.confidence * 100) >= 80 ? "high" : Math.round(f.confidence * 100) >= 50 ? "mid" : "low"}`}>
                置信度 {Math.round((f.confidence || 0) * 100)}%
              </span>
            </div>
            {f.entry && <div className="muted">入口：{f.entry}</div>}
            {f.business_goal && (
              <div className="flow-goal">🎯 业务目标：{f.business_goal}</div>
            )}
            <ol className="steps">
              {f.steps?.map((st) => {
                const ok = (f.satisfied_steps || []).includes(st);
                return (
                  <li key={st} className={ok ? "ok" : "miss"}>
                    <span className="step-name">{st}</span>
                    <span className="step-tag">{ok ? "✓ 已实现" : "✗ 未找到证据"}</span>
                  </li>
                );
              })}
            </ol>
            <div className="muted">已实现 {sat}/{total}</div>
            {f.failure_paths?.length > 0 && (
              <div className="flow-meta">
                <span className="meta-label">失败路径：</span>
                <ul className="inline-list">
                  {f.failure_paths.map((p, i) => (
                    <li key={i}>{p}</li>
                  ))}
                </ul>
              </div>
            )}
            {f.tests?.length > 0 && (
              <div className="flow-meta">
                <span className="meta-label">相关测试：</span>
                <ul className="inline-list">
                  {f.tests.map((t, i) => (
                    <li key={i}>{t}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
