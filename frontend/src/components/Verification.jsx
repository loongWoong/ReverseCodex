import React from "react";

export default function Verification({ project }) {
  const ver = project.verification || {};
  const drift = ver.drift || [];
  const unmapped = ver.code_vs_ontology?.unmapped_symbols || [];
  const constraints = ver.constraints || [];
  const rules = project.rules || [];
  const summary = ver.summary || {};

  return (
    <div className="verify">
      <div className="card">
        <h3>架构漂移 & 循环依赖（Architecture Drift）</h3>
        {drift.length === 0 && <p className="muted">未检测到明显漂移。</p>}
        {drift.map((d, i) => (
          <div className="drift-item" key={i}>
            <span className={`sev sev-${d.severity}`}>{d.severity}</span> {d.desc}
            <div className="muted small">{d.evidence}</div>
          </div>
        ))}
      </div>

      <div className="card">
        <h3>
          业务规则 / 不变量校验（Rule / Invariant · 功能边界 &amp; 注意事项）
        </h3>
        <p className="muted small">
          违反数：<b className={summary.rules_violated ? "delta-bad" : "delta-good"}>{summary.rules_violated ?? 0}</b>
          （自动校验 {constraints.filter((c) => c.checkable).length} / 声明式 {constraints.filter((c) => !c.checkable).length}）
        </p>
        {rules.length === 0 && <p className="muted">暂无规则。</p>}
        {rules.map((r) => (
          <div className={`rule ${r.violated ? "rule-violated" : ""}`} key={r.id}>
            <div>
              <b>{r.id}</b> · {r.desc}{" "}
              <span className={`sev sev-${r.severity}`}>{r.severity}</span>{" "}
              {r.violated ? (
                <span className="badge-bad">🚨 违反</span>
              ) : r.checkable ? (
                <span className="badge-ok">✅ 已校验</span>
              ) : (
                <span className="badge-info">ℹ️ 声明式</span>
              )}
            </div>
            {r.forbid?.length > 0 && <div className="muted small">禁止：{r.forbid.join("，")}</div>}
            {r.allow?.length > 0 && <div className="muted small">允许：{r.allow.join("，")}</div>}
            {r.violated && (
              <div className="rule-evidence">
                {r.evidence?.map((e, i) => (
                  <div key={i} className="delta-bad">⚠ {e}</div>
                ))}
              </div>
            )}
          </div>
        ))}
      </div>

      <div className="card">
        <h3>未映射到本体的符号（潜在新概念）</h3>
        <p className="muted">这些业务符号尚未对应到领域本体，可能需要补充本体概念（design-v2 第十一章）。</p>
        {unmapped.length === 0 && <p className="muted">全部已映射。</p>}
        <ul className="unmapped">
          {unmapped.slice(0, 30).map((u, i) => (
            <li key={i}>{u.name} <span className="muted small">({u.kind} @ {u.file})</span></li>
          ))}
        </ul>
      </div>
    </div>
  );
}
