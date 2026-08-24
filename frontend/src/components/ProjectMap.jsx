import React, { useMemo, useState } from "react";

const KIND_COLOR = {
  module: "#64748b",
  class: "#0ea5e9",
  function: "#22c55e",
  api: "#f59e0b",
  component: "#14b8a6",
  flow: "#a855f7",
  rule: "#ef4444",
  requirement: "#ec4899",
};

export default function ProjectMap({ project }) {
  const nodes = project.nodes || [];
  const edges = project.edges || [];
  const [sel, setSel] = useState(null);
  const [filter, setFilter] = useState(new Set());

  const kinds = useMemo(() => [...new Set(nodes.map((n) => n.kind))], [nodes]);

  const shown = useMemo(
    () => nodes.filter((n) => filter.size === 0 || filter.has(n.kind)),
    [nodes, filter]
  );

  // 圆环布局
  const pos = useMemo(() => {
    const map = {};
    const R = 250, cx = 450, cy = 320;
    shown.forEach((n, i) => {
      const a = (i / Math.max(1, shown.length)) * Math.PI * 2;
      map[n.id] = { x: cx + R * Math.cos(a), y: cy + R * Math.sin(a) };
    });
    return map;
  }, [shown]);

  const adj = useMemo(() => {
    const m = {};
    edges.forEach((e) => {
      (m[e.src] ||= new Set()).add(e.dst);
      (m[e.dst] ||= new Set()).add(e.src);
    });
    return m;
  }, [edges]);

  const highlight = sel ? new Set([sel, ...(adj[sel] || [])]) : null;

  return (
    <div className="map">
      <div className="map-controls">
        {kinds.map((k) => (
          <label key={k} className="chip">
            <input
              type="checkbox"
              checked={!filter.has(k)}
              onChange={() =>
                setFilter((prev) => {
                  const n = new Set(prev);
                  n.has(k) ? n.delete(k) : n.add(k);
                  return n;
                })
              }
            />
            <span className="dot" style={{ background: KIND_COLOR[k] || "#888" }} />
            {k}
          </label>
        ))}
      </div>

      <svg viewBox="0 0 900 640" className="graph">
        {edges.map((e, i) => {
          const a = pos[e.src], b = pos[e.dst];
          if (!a || !b) return null;
          const on = highlight && highlight.has(e.src) && highlight.has(e.dst);
          return (
            <line
              key={i}
              x1={a.x} y1={a.y} x2={b.x} y2={b.y}
              stroke={on ? "#ef4444" : "#cbd5e1"}
              strokeWidth={on ? 2 : 0.8}
              opacity={highlight && !on ? 0.15 : 0.6}
            />
          );
        })}
        {shown.map((n) => {
          const p = pos[n.id];
          const on = !highlight || highlight.has(n.id);
          return (
            <g key={n.id} transform={`translate(${p.x},${p.y})`} className="nodeg" onClick={() => setSel(n.id)} opacity={on ? 1 : 0.2}>
              <circle r={n.kind === "flow" ? 9 : 6} fill={KIND_COLOR[n.kind] || "#888"} />
              <text x={10} y={4} fontSize={10} fill="#334155">
                {n.name.length > 18 ? n.name.slice(0, 18) + "…" : n.name}
              </text>
            </g>
          );
        })}
      </svg>

      {sel && (
        <div className="node-detail">
          <h4>{nodes.find((n) => n.id === sel)?.name}</h4>
          <div className="muted">{sel}</div>
          <div>类型：{nodes.find((n) => n.id === sel)?.kind}</div>
          <div>邻居（{adj[sel]?.size || 0}）：</div>
          <ul>
            {[...(adj[sel] || [])].slice(0, 12).map((id) => (
              <li key={id}>{(nodes.find((n) => n.id === id)?.name) || id}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
