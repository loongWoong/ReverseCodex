# ReverseCodex · 代码 → 心智模型工具

> 把 Codex 的"意图 → 代码"逻辑**反转**：复杂代码 → 梳理逻辑 → 随代码变更增量更新 →
> 提炼核心主流程 / 注意事项 / 功能边界 → 对照意图分析缺口与偏差度。

本仓库是 `deep-project-analysis` 在 `codex-zen` 上的产物延伸：先分析了 Codex 源码
（见 `analysis/` 三对报告），再**参考其架构**实现一个反向 Agent 工具。

## 三个输入文件（原始意图 + 两版设计）
- `mind` —— 原始意图：Vibe Coding 后代码膨胀、人脑无法掌控，需要一个"反向 Codex"。
- `design-v1` —— 五层系统 + Agent Loop + 证据层级 + 语义知识图谱 + 四 Agent + 风险分。
- `design-v2` —— 以**本体（Ontology）**为核心的双层认知框架 + 四真相 + 影响"三圈"。

本实现综合了两版设计，并**参考 Codex 的架构**落地。

## 架构如何参考 Codex
| Codex 概念 | ReverseCodex 对应 |
|---|---|
| `codex_protocol` 的 Op/Event 边界 | `backend/protocol.py`：`Op`(前端→引擎) / `Event`(引擎→前端) 解耦 UI 与内核 |
| `core` 的 Agent Loop（回合采样循环） | `backend/core/analyzer.py`：Observe→Map→Hypothesize→Verify→Record→Impact 串行 turn |
| `FunctionTool` 工具运行时 | `backend/core/tools.py`：调查工具（get_symbol/find_callers/query_graph…），**只读不写** |
| 状态/历史/rollout 持久化 | `backend/core/knowledge_graph.py`：SQLite 同时充当**关系库 + 图库**（nodes/edges 表） |
| 沙箱/Guardian 的"失败闭合" | `core/verification.py`：四真相校验，缺口/漂移必须显式标出（可审计） |
| 证据层级（事实 vs 推断） | parser 产出 `evidence_level="fact"`，语义层 `="inferred"` 且强制附证据 |
| 调用图 / 历史的可审计持久化 | `core/knowledge_graph.py`：`nodes/edges` 图 + 关系表；循环依赖漂移检测；本体版本指纹 |
| 调查工具不编辑代码 | `core/tools.py` 的 `get_git_diff` 已接入 `analyzer.sync` 增量同步主流程 |

## 目录结构
```
ReverseCodex/
├── mind / design-v1 / design-v2   # 原始意图与两版设计（输入）
├── ontology/                      # 双层本体（design-v2）
│   ├── core.yaml                  #   通用软件本体（稳定）
│   └── domain.yaml                #   项目领域本体（shop 示例）
├── backend/                       # Python 后端（纯 stdlib，参考 Codex 架构）
│   ├── protocol.py                #   Op/Event 协议边界
│   ├── app.py                     #   REST 服务（/api/scan, /sync, /context, /impact, /intent…）
│   ├── core/
│   │   ├── parser.py              #   代码事实抽取（ast + 正则，事实来源）+ 状态机转换抽取
│   │   ├── ontology.py            #   双层本体 + 代码→语义映射
│   │   ├── knowledge_graph.py     #   SQLite：关系库 + 图库
│   │   ├── impact.py              #   三圈影响分析 + 风险分
│   │   ├── verification.py        #   四真相校验（缺口/漂移/意图符合度）
│   │   ├── analyzer.py            #   编排器 / Agent Loop
│   │   ├── llm.py                 #   可插拔语义抽取（默认启发式）
│   │   └── tools.py               #   调查工具运行时
│   └── reversecodex.db            #   运行生成的 SQLite 数据库
├── frontend/                      # React + Vite 前端
│   └── src/
│       ├── App.jsx                #   扫描栏 + 6 个标签页
│       ├── api.js                 #   调用后端 /api
│       └── components/            #   Overview / ProjectMap / Flows / Impact / Intent / Verification
└── sample_project/                # 演示用迷你电商（shop），含一个刻意缺口
```

## 运行
```bash
# 1) 后端（终端 A）
cd ReverseCodex/backend
python3 app.py            # 默认 :8000；建议 PORT=8077 python3 app.py

# 2) 前端（终端 B）
cd ReverseCodex/frontend
npm install
npm run dev              # 默认 :5173，已配置 /api 代理到后端 8077

# 3) 打开 http://localhost:5173
#    - 右上角输入绝对路径并点击「扫描(SCAN)」，例如：
#      /Users/wanglongzhen/Downloads/codex-zen/ReverseCodex/sample_project
#    - 依次查看：项目概览 / 项目地图(图) / 核心流程 / 变更影响 / 意图偏差 / 校验漂移
```

## 快速演示（sample_project）
示例 `shop` 的领域本体要求：取消流程含 4 步 `validate_window / release_inventory /
close_payment / send_notification`，且状态机禁止 `CANCELLED → PAID`。

- `order.py` 的 `OrderService.cancel` 调用了后三步，但时间窗校验函数命名为 `check_time`
  （而非 `validate_window`）→ 流程 **Cancellation 置信度 0.85**、意图 **R4 = gap**。
- `order.py` 的 `reopen()` 把 `CANCELLED` 直接置为 `PAID`，触发 **OrderStateTransition 约束违反**
  （`method=state_machine`，附 `reopen` 行级证据），体现 G2「约束/注意事项真正被校验」。
- 在「同步」标签点「对比 HEAD~1…HEAD」：自动 `git diff` 出改动符号、跑三圈影响、产出
  **Cognitive Diff**（意图符合度、新增违反、断裂/新增流程）+ 风险分，体现 G1「代码一改自动更新心智模型」。
- 在「同步」标签点「导出 PROJECT_CONTEXT.md」：生成 AI 可消费的 `# 项目心智模型`（Phase 4）。

在「变更影响」中输入 `cancel release close_payment`，可看到沿本体传播的三圈影响与风险分。

## 可扩展性
- **换语言**：`core/parser.py` 用 `ast`（Python）+ 正则（JS/TS）；生产可替换为 tree-sitter。
- **换图存储**：当前 SQLite `edges` 表即图；可按需迁移到 Neo4j（接口已在 `knowledge_graph.py`）。
- **接真实 LLM**：设置 `OPENAI_API_KEY` + `RC_LLM_ENABLED=1`，语义归纳自动切换为模型调用（失败回退启发式）。
- **增量更新**：`POST /api/projects/<pid>/sync`（Git 自动 diff + Cognitive Diff）实现 design-v1 的 Incremental Intelligence；另有 `/impact` 手动符号接口。
- **本体版本化**：每次本体文件变更生成 `ontology_version` 指纹，存入 `summary` 以便跨版本漂移比对。
