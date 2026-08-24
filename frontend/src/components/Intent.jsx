import React, { useState } from "react";
import { api } from "../api.js";

export default function Intent({ project, pid }) {
  const reqs = project.intents || [];
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState("");

  async function addIntent() {
    const t = text.trim();
    if (!t) return;
    const next = [
      ...reqs,
      { id: "R" + (reqs.length + 1), text: t, satisfied_by: [], status: "unverifiable" },
    ];
    await api.setIntent(pid, next);
    setText("");
    setEditing(false);
    // 简单刷新：重新拉取
    window.location.reload();
  }

  return (
    <div className="intent">
      <p className="muted">
        意图模型（Intent Model）对照实现模型：每条需求被代码符号满足则 ✓，否则标记缺口（design-v1 第十三章）。
      </p>
      <div className="card">
        <h3>需求符合度</h3>
        {reqs.map((r) => (
          <div className="req" key={r.id}>
            <span className={`req-status ${r.status}`}>{r.status === "satisfied" ? "✓" : r.status === "gap" ? "✗" : "?"}</span>
            <div className="req-body">
              <div><b>{r.id}</b> · {r.text}</div>
              {r.evidence?.length > 0 && <div className="muted small">{r.evidence.join("；")}</div>}
            </div>
          </div>
        ))}
      </div>

      <div className="intent-add">
        {!editing ? (
          <button onClick={() => setEditing(true)}>+ 添加意图/需求</button>
        ) : (
          <div className="intent-add-form">
            <input placeholder="例如：用户取消订单后必须记录审计日志" value={text} onChange={(e) => setText(e.target.value)} />
            <button onClick={addIntent}>保存</button>
            <button onClick={() => setEditing(false)}>取消</button>
          </div>
        )}
      </div>
    </div>
  );
}
