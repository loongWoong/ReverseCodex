import React from "react";

function Stat({ label, value, tone }) {
  return (
    <div className={`stat ${tone || ""}`}>
      <div className="stat-val">{value}</div>
      <div className="stat-label">{label}</div>
    </div>
  );
}

export default function Overview({ project }) {
  const s = project.summary?.stats || {};
  const cov = project.summary?.intent_coverage_pct ?? 0;
  const ver = project.verification?.summary || {};
  return (
    <div className="overview">
      <h2>{project.project.name}</h2>
      <p className="muted">{project.project.repo_path}</p>
      <p className="summary-text">{project.summary?.summary_text}</p>

      <div className="stat-grid">
        <Stat label="模块" value={s.modules} />
        <Stat label="函数" value={s.functions} />
        <Stat label="核心流程" value={s.flows} />
        <Stat label="业务规则" value={s.rules} />
        <Stat label="需求条目" value={s.requirements} />
        <Stat label="高风险区域" value={ver.high_risk ?? s.high_risk} tone={(ver.high_risk ?? 0) > 0 ? "warn" : ""} />
        <Stat label="架构漂移" value={ver.drift_total ?? 0} tone={(ver.drift_total ?? 0) > 0 ? "warn" : ""} />
        <Stat label="未映射符号" value={ver.unmapped_total ?? 0} />
      </div>

      <div className="card">
        <h3>意图符合度（Intent Coverage）</h3>
        <div className="bigcov">{cov}<span>%</span></div>
        <div className="covbars">
          {Object.entries(project.verification?.semantic_vs_intent?.coverage || {}).map(([k, v]) => (
            <div className="covbar" key={k}>
              <span className="covbar-label">{k}</span>
              <div className="covbar-track">
                <div className="covbar-fill" style={{ width: v + "%" }} />
              </div>
              <span className="covbar-val">{v}%</span>
            </div>
          ))}
        </div>
      </div>

      <div className="card">
        <h3>四真相一致性</h3>
        <ul className="truths">
          <li>❌ Code↔Ontology 不一致：未映射符号 {ver.unmapped_total ?? 0} 个</li>
          <li>⚠ Semantic↔Intent：需求缺口 {ver.requirements_total - ver.requirements_satisfied} 条</li>
          <li>⚠ 架构漂移：{ver.drift_total ?? 0} 处</li>
        </ul>
      </div>
    </div>
  );
}
