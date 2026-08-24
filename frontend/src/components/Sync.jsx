import React, { useState } from "react";
import { api } from "../api.js";

function Delta({ before, after, invert }) {
  // invert: 数值下降视为变好（如 violations）
  if (before === null || after === null) return <span className="muted small">—</span>;
  const d = after - before;
  if (d === 0) return <span className="muted small">{after}</span>;
  const good = invert ? d < 0 : d > 0;
  const cls = good ? "delta-good" : "delta-bad";
  const sign = d > 0 ? "+" : "";
  return (
    <span className={cls}>
      {before} → <b>{after}</b> ({sign}{d})
    </span>
  );
}

export default function Sync({ pid }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [err, setErr] = useState("");

  async function onSync() {
    setLoading(true);
    setErr("");
    try {
      const d = await api.sync(pid, {});
      setData(d);
    } catch (e) {
      setErr(e.message);
    } finally {
      setLoading(false);
    }
  }

  async function onExportContext() {
    try {
      const md = await api.context(pid);
      const blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "PROJECT_CONTEXT.md";
      document.body.appendChild(a);
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setErr(e.message);
    }
  }

  const diff = data?.cognitive_diff;
  const risk = diff?.impact_risk || data?.impact?.risk;

  return (
    <div className="sync">
      <div className="card">
        <h3>增量同步 · 认知差异（Cognitive Diff）</h3>
        <p className="muted">
          design-v1 增量智能：代码一改，自动重建心智模型并对比前后差异；优先走 git diff，
          非 git 仓库自动退化为全量重扫。
        </p>
        <div className="sync-actions">
          <button onClick={onSync} disabled={loading}>
            {loading ? "同步中…" : "同步 (Sync)"}
          </button>
          <button onClick={onExportContext}>导出 PROJECT_CONTEXT.md</button>
        </div>
        {err && <div className="err">⚠ {err}</div>}

        {data && !diff && (
          <div className="muted small">本次同步未检测到 git 变更文件；已执行全量重扫对比。</div>
        )}
      </div>

      {diff && (
        <>
          <div className="card">
            <h3>心智模型前后对比</h3>
            <div className="kv">
              <div><span className="muted">意图符合度</span><Delta before={diff.intent_coverage?.before} after={diff.intent_coverage?.after} /></div>
              <div><span className="muted">约束违反数</span><Delta before={diff.rules_violated?.before} after={diff.rules_violated?.after} invert /></div>
              <div><span className="muted">架构漂移数</span><Delta before={diff.drift?.before} after={diff.drift?.after} invert /></div>
              <div><span className="muted">同步方式</span>{data.is_git ? "git diff" : "全量重扫"}</div>
              {data.commit && <div><span className="muted">代码 commit</span><code>{data.commit}</code>（本体版本与 git 强绑定）</div>}
            </div>

            {diff.rules_newly_violated?.length > 0 && (
              <div className="alert-bad">
                🚨 新引入的约束违反：{diff.rules_newly_violated.join("，")}
              </div>
            )}
            {diff.requirements_changed?.length > 0 && (
              <div>
                <div className="sub">需求状态变化</div>
                {diff.requirements_changed.map((r) => (
                  <div className="req" key={r.id}>
                    <span className={`req-status ${r.after}`}>{r.after === "satisfied" ? "✓" : r.after === "gap" ? "✗" : "?"}</span>
                    <div className="req-body">
                      <div><b>{r.id}</b> · {r.text}</div>
                      <div className="muted small">{r.before} → {r.after}</div>
                    </div>
                  </div>
                ))}
              </div>
            )}
            {diff.flows_broken?.length > 0 && (
              <div>
                <div className="sub">断裂的流程（丢失步骤）</div>
                {diff.flows_broken.map((f) => (
                  <div className="drift-item" key={f.flow}>
                    <b>{f.flow}</b> 丢失：{f.lost_steps.join("，")}
                  </div>
                ))}
              </div>
            )}
            {diff.flows_gained?.length > 0 && (
              <div>
                <div className="sub">补全的流程（新增步骤）</div>
                {diff.flows_gained.map((f) => (
                  <div className="rule" key={f.flow}>
                    <b>{f.flow}</b> 新增：{f.gained_steps.join("，")}
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="card">
            <h3>本次变更的三圈影响</h3>
            <div className="kv">
              <div><span className="muted">风险等级</span>
                <span className={`sev sev-${(risk?.level || "low")}`}>{risk?.level || "—"}</span>
                {risk?.max_risk_score != null && <span className="muted small">（score {risk.max_risk_score}）</span>}
              </div>
              <div><span className="muted">变更文件</span>{diff.changed_files?.join("，") || "—"}</div>
              <div><span className="muted">变更符号</span>{diff.changed_symbols?.join("，") || "—"}</div>
            </div>
            {data.impact && (
              <div className="impact-circles">
                <div className="circle c1">
                  <div className="ctitle">① 代码圈</div>
                  <ul>
                    {(data.impact.circle1_code?.affected_symbols || []).slice(0, 15).map((s) => <li key={s}>{s}</li>)}
                  </ul>
                </div>
                <div className="circle c2">
                  <div className="ctitle">② 业务圈</div>
                  <div className="muted small">流程：{(data.impact.circle2_business?.flows || []).map((f) => f.flow).join("，")}</div>
                  <div className="muted small">规则：{(data.impact.circle2_business?.rules || []).join("，")}</div>
                </div>
                <div className="circle c3">
                  <div className="ctitle">③ 意图圈</div>
                  <div className="muted small">需求：{(data.impact.circle3_intent?.requirements || []).join("，")}</div>
                </div>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
