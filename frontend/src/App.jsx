import React, { useEffect, useState, useCallback, useRef } from "react";
import { api } from "./api.js";
import Overview from "./components/Overview.jsx";
import ProjectMap from "./components/ProjectMap.jsx";
import Flows from "./components/Flows.jsx";
import Impact from "./components/Impact.jsx";
import Intent from "./components/Intent.jsx";
import Verification from "./components/Verification.jsx";
import Sync from "./components/Sync.jsx";
import Ontology from "./components/Ontology.jsx";

const TABS = [
  { key: "overview", label: "项目概览" },
  { key: "map", label: "项目地图(图)" },
  { key: "flows", label: "核心流程" },
  { key: "impact", label: "变更影响" },
  { key: "sync", label: "同步/认知差异" },
  { key: "intent", label: "意图偏差" },
  { key: "verify", label: "校验/约束" },
  { key: "ontology", label: "本体生成" },
];

export default function App() {
  const [projects, setProjects] = useState([]);
  const [pid, setPid] = useState(null);
  const [project, setProject] = useState(null);
  const [tab, setTab] = useState("overview");
  const [repoPath, setRepoPath] = useState("");
  const [scanning, setScanning] = useState(false);
  const [err, setErr] = useState("");
  // 文件夹选择：隐藏的原生目录选择器 + 可选的浏览器内目录树
  const [dirInput, setDirInput] = useState("");
  const [browse, setBrowse] = useState(null);
  const [browseErr, setBrowseErr] = useState("");
  const fileRef = useRef(null);

  async function refreshBrowse(path) {
    if (!path) {
      setBrowse(null);
      return;
    }
    setBrowseErr("");
    try {
      const b = await api.browse(path);
      setBrowse(b);
    } catch (e) {
      setBrowseErr(e.message);
      setBrowse(null);
    }
  }

  // 用户通过「选择文件夹」按钮挑目录后：浏览器只给相对路径，交给后端还原真实绝对路径
  async function onPickDir(e) {
    const files = e.target.files;
    if (!files || files.length === 0) return;
    const relPaths = Array.from(files)
      .map((f) => f.webkitRelativePath || f.name)
      .filter(Boolean);
    if (relPaths.length === 0) return;
    setErr("");
    try {
      const res = await api.resolveDir(relPaths);
      const abs = res.resolved;
      if (abs) {
        chooseDir(abs);
        setErr("");
      } else {
        // 后端也没定位到（罕见，如目录在后端不可达的文件系统）：退回提示用户粘贴
        const root = relPaths[0].split("/")[0];
        setDirInput(root);
        setErr("已读取文件夹「" + root + "」，但服务端无法定位其绝对路径。请在下方粘贴完整路径，或用右侧「浏览」导航选择。");
      }
    } catch (err2) {
      setErr("解析目录失败：" + err2.message);
    } finally {
      // 清空 input，允许再次选择同一目录触发 onChange
      if (fileRef.current) fileRef.current.value = "";
    }
  }

  function chooseDir(path) {
    setRepoPath(path);
    setDirInput(path);
    setErr("");
    refreshBrowse(path);
  }

  function onManualChange(e) {
    const v = e.target.value;
    setRepoPath(v);
    setDirInput(v);
    if (v.trim()) refreshBrowse(v.trim());
    else setBrowse(null);
  }

  const loadProjects = useCallback(async () => {
    try {
      const ps = await api.projects();
      setProjects(ps);
      if (ps.length && !pid) {
        setPid(ps[0].id);
      }
    } catch (e) {
      setErr(e.message);
    }
  }, [pid]);

  const loadProject = useCallback(async (id) => {
    if (!id) return;
    try {
      const p = await api.project(id);
      setProject(p);
    } catch (e) {
      setErr(e.message);
    }
  }, []);

  useEffect(() => {
    loadProjects();
  }, [loadProjects]);

  useEffect(() => {
    loadProject(pid);
  }, [pid, loadProject]);

  async function onScan() {
    if (!repoPath.trim()) {
      setErr("请输入仓库绝对路径");
      return;
    }
    setScanning(true);
    setErr("");
    try {
      const res = await api.scan(repoPath.trim());
      setPid(res.project_id);
      await loadProjects();
      await loadProject(res.project_id);
      setTab("overview");
    } catch (e) {
      setErr(e.message);
    } finally {
      setScanning(false);
    }
  }

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="logo">⇄</span>
          <div>
            <div className="title">ReverseCodex</div>
            <div className="subtitle">代码 → 心智模型 · 参考 Codex 架构的反向 Agent</div>
          </div>
        </div>
        <div className="scanbar">
          <input
            placeholder="仓库绝对路径，例如 /path/to/your/project"
            value={repoPath}
            onChange={onManualChange}
            onKeyDown={(e) => e.key === "Enter" && onScan()}
          />
          <button className="pick-btn" onClick={() => fileRef.current?.click()} type="button">
            选择文件夹
          </button>
          <input
            ref={fileRef}
            type="file"
            webkitdirectory=""
            directory=""
            multiple
            style={{ display: "none" }}
            onChange={onPickDir}
          />
          <button className="scan-btn" onClick={onScan} disabled={scanning}>
            {scanning ? "分析中…" : "扫描"}
          </button>
        </div>
        <select className="projsel" value={pid || ""} onChange={(e) => setPid(e.target.value)}>
          {projects.length === 0 && <option value="">（暂无项目）</option>}
          {projects.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name} · {p.id}
            </option>
          ))}
        </select>
      </header>

      {err && <div className="err">⚠ {err}</div>}

      <div className="browse-panel">
        <div className="browse-head">
          <span className="browse-title">目录浏览</span>
          <span className="browse-hint">点选子目录逐级进入，点「选择此目录」即可作为扫描目标</span>
        </div>
        <div className="browse-body">
          <div className="browse-crumbs">
            {browse ? (
              <>
                <button className="crumb" onClick={() => browse.parent && chooseDir(browse.parent)}>
                  ← 上级
                </button>
                <span className="crumb-current">{browse.path}</span>
                <button className="crumb-select" onClick={() => chooseDir(browse.path)}>
                  选择此目录
                </button>
              </>
            ) : (
              <span className="muted small">在上方输入路径后，这里会显示该目录的子目录</span>
            )}
          </div>
          {browseErr && <div className="browse-err">{browseErr}</div>}
          {browse && !browse.readable && browse.exists && (
            <div className="browse-err">该目录不可读或无权限访问</div>
          )}
          {browse && browse.readable && (
            <div className="browse-list">
              {browse.dirs.length === 0 && <span className="muted small">（无子目录）</span>}
              {browse.dirs.map((d) => (
                <button
                  key={d}
                  className="browse-item"
                  onClick={() => chooseDir(browse.path === "/" ? "/" + d : browse.path + "/" + d)}
                >
                  <span className="folder-glyph">▸</span>
                  {d}
                </button>
              ))}
            </div>
          )}
        </div>
      </div>

      <nav className="tabs">
        {TABS.map((t) => (
          <button
            key={t.key}
            className={tab === t.key ? "tab active" : "tab"}
            onClick={() => setTab(t.key)}
          >
            {t.label}
          </button>
        ))}
      </nav>

      <main className="content">
        {!project && <div className="empty">先在右上角输入仓库路径并点击「扫描」构建心智模型。</div>}
        {project && tab === "overview" && <Overview project={project} />}
        {project && tab === "map" && <ProjectMap project={project} />}
        {project && tab === "flows" && <Flows project={project} />}
        {project && tab === "impact" && <Impact pid={pid} />}
        {project && tab === "sync" && <Sync pid={pid} />}
        {project && tab === "intent" && <Intent project={project} pid={pid} />}
        {project && tab === "verify" && <Verification project={project} pid={pid} />}
        {project && tab === "ontology" && <Ontology project={project} />}
      </main>
    </div>
  );
}
