// ReverseCodex 前端 API 封装：所有请求走后端 /api（见 backend/app.py）
const BASE = "/api";

async function req(path, opts) {
  const res = await fetch(BASE + path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const json = await res.json();
  if (!json.ok) throw new Error(json.error || "request failed");
  return json.data;
}

export const api = {
  health: () => req("/health"),
  projects: () => req("/projects"),
  browse: (path) =>
    req("/browse?path=" + encodeURIComponent(path || "")),
  resolveDir: (relPaths) =>
    req("/resolve_dir", { method: "POST", body: JSON.stringify({ rel_paths: relPaths }) }),
  scan: (repo_path, project_name) =>
    req("/scan", { method: "POST", body: JSON.stringify({ repo_path, project_name }) }),
  project: (pid) => req(`/projects/${pid}`),
  map: (pid) => req(`/projects/${pid}/map`),
  flows: (pid) => req(`/projects/${pid}/flows`),
  rules: (pid) => req(`/projects/${pid}/rules`),
  verification: (pid) => req(`/projects/${pid}/verification`),
  sync: (pid, body) =>
    req(`/projects/${pid}/sync`, { method: "POST", body: JSON.stringify(body || {}) }),
  context: (pid) => req(`/projects/${pid}/context`),
  impact: (pid, symbols) =>
    req(`/projects/${pid}/impact?` + symbols.map((s) => `symbol=${encodeURIComponent(s)}`).join("&")),
  setIntent: (pid, requirements) =>
    req(`/projects/${pid}/intent`, { method: "POST", body: JSON.stringify({ requirements }) }),
  tool: (name, project_id, args) =>
    req("/tools", { method: "POST", body: JSON.stringify({ name, project_id, args: args || {} }) }),
  ontologySuggest: (repo_path) =>
    req("/ontology/suggest", { method: "POST", body: JSON.stringify({ repo_path }) }),
};
