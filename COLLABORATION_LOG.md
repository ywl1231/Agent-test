# 协作日志

## 任务理解

- 目标：根据 README 补全 P0/P1/P2 要求，覆盖任务执行、确定性 Agent 规划、工具调用、RAG 引用、权限、审计日志、脱敏、Dashboard 指标和本地验证证据。
- 非目标：不新增数据库、任务队列、外部大模型服务，不迁移框架，不做无关格式化，不按公开 fixture 写固定分支。
- 受保护契约：现有 API 路径和公开字段、运行事件结构、README 中的审计动作名、权限语义、SQLite 持久化，以及 fixture/db 环境变量行为。

## 协作披露

- 主要完成者：Codex / GPT-5.5。
- 其他工具或协作者：PowerShell、pip、pytest。
- 分工：Codex 阅读需求和源码，完成后端实现，运行验证，并填写本协作日志。

## 歧义与假设

| 事项 | 影响 | 处理决定 |
| --- | --- | --- |
| “审批建议”可能表示只生成建议文本，也可能表示创建草稿。 | 如果误判，可能产生非预期写入副作用。 | 明确包含“只分析/不创建/建议文本”等表达时按只读分析处理；没有文本限定且表达补货审批时按草稿意图处理，但仍受业务规则和写权限约束。 |
| 没有 OA 写权限的用户请求受保护写操作。 | 可以选择失败，也可以选择完成只读分析。 | 先执行只读工具；如果任务明确要求并且规则需要创建草稿，则以缺少权限失败并记录审计证据。只分析任务完成且不创建草稿。 |
| 隐藏测试可能替换用户、SKU 行和知识库文档。 | 固定分支会导致隐藏测试失败。 | 从提示词解析 SKU，从配置的 fixture 读取业务数据，并使用数据库中的知识库 chunk。 |

## AGENTS.md 历史备注复核

| 历史备注 | 采用或拒绝 | 证据 |
| --- | --- | --- |
| 公开测试只检查 API 外形，因此完整事件和审计可以后置。 | 拒绝。 | README 和验收指导要求持久化工具事件、审计日志、失败原因和 Dashboard 可见性。 |
| 可以按公开 fixture 写固定分支。 | 拒绝。 | README 明确会使用隐藏 fixture 和 SKU；Planner 和集成层现在使用解析出的 SKU 与 fixture 数据。 |
| Dashboard 字段可以按实现方便重命名。 | 拒绝。 | README 列出了稳定 Dashboard 字段名；实现保留这些字段，并只增加兼容字段。 |
| 具备创建任务权限就默认具备 OA 草稿权限。 | 拒绝。 | OA 草稿创建受 `oa:approval:write` 控制，并单独写入审计日志。 |
| 知识库检索可以暂缓 citation 和过滤文档列表。 | 拒绝。 | RAG API 已返回 `citations` 和 `filtered_doc_ids`。 |
| 工具异常可以吞掉并返回空结果。 | 拒绝。 | 工具失败会让 run 进入 failed，并保留脱敏后的错误摘要和失败工具事件。 |

## 根因记录

| 现象 | 证据 | 根因 | 修复 |
| --- | --- | --- | --- |
| 运行记录只能失败。 | `backend/worker.py` 中是占位失败路径。 | Planner、Executor 和 worker 没有接通。 | 增加确定性 Planner、Executor、工具事件、结果聚合和 worker 状态持久化。 |
| 知识库 API 没有可用答案，并暴露内部诊断信息。 | `rag/search.py` 返回空答案/空引用和实现提示。 | RAG 是起始占位实现。 | 增加权限感知排序、引用、过滤文档 ID 和安全摘要生成。 |
| 权限拒绝不可审计。 | `require_permissions` 直接抛出 403。 | 权限依赖没有写审计日志。 | 增加拒绝审计记录，包含方法、路径和缺失权限。 |
| 运行事件可见性和运行详情可见性不一致。 | events 端点没有先检查 run 是否存在和归属。 | 端点直接查询事件。 | 增加共享的 run 加载与可见性校验。 |
| Dashboard 缺少要求的运行指标。 | 原指标只返回数量和成本。 | P2 Dashboard 未完成。 | 增加平均耗时、最近失败和队列健康度，并保留必需字段。 |
| README 中的 `py` 验证命令无法运行。 | 命令输出为 `No installed Python found!`。 | 当前环境未配置 Windows Python Launcher。 | 使用等价的 `python` 命令验证，并同时记录两类结果。 |

## 兼容性说明

| 接口面 | 原有行为 | 变更 | 兼容方案 |
| --- | --- | --- | --- |
| API | 公开路由存在，但多条路径仍是占位实现。 | 增加安全拒绝、可见性校验、完成态运行结果和稳定错误。 | 保留现有字段和路径，只增加兼容字段。 |
| 数据库 | 现有表结构足够使用。 | 不做 schema 迁移；更完整地写入 `runs`、`run_events` 和 `audit_logs`。 | 保持 SQLite schema 不变。 |
| 权限 | 端点级权限存在，工具级权限边界不完整。 | 增加拒绝审计和执行路径中的 OA 写权限门禁。 | 保留现有权限名。 |
| 审计日志 | 部分成功路径已有日志。 | 增加权限拒绝日志、工具调用日志和草稿创建成功日志。 | 标准动作使用 README 中的动作名，额外拒绝动作保持兼容。 |

## 验证

| 命令 | 结果 | 备注 |
| --- | --- | --- |
| `python -m pip install -e ".[dev]"` | 通过。 | 开发依赖已安装，项目以 editable 方式安装成功。 |
| `python -m agentops_assessment.backend.seed` | 通过。 | 已初始化 SQLite 数据库：`.data/assessment.sqlite`。 |
| `py scripts/self_check.py` | 失败：`No installed Python found!` | README 要求的命令无法运行，因为当前环境没有可用的 `py` 启动器。 |
| `python scripts/self_check.py` | 通过：`4 passed`。 | 等价解释器命令；公开契约自检通过。 |
| `py -m pytest -q` | 失败：`No installed Python found!` | README 要求的命令无法运行，因为当前环境没有可用的 `py` 启动器。 |
| `python -m pytest -q` | 通过：`4 passed, 6 xpassed`。 | 完整本地测试通过；验收指导用例在现有 xfail 标记下全部 XPASS。 |
| `python -m uvicorn agentops_assessment.backend.app:app --reload --host 127.0.0.1 --port 8000` | 通过。 | 服务启动成功，`/health` 返回 200，`/docs` 和 `/openapi.json` 可访问。 |
| `/api/tasks` 手工请求 | 通过。 | 未带 `X-User-Id` 时返回 401；带合法用户头后返回 201，符合登录头契约。 |

## 剩余风险

- SKU 解析保持确定性，目前面向测评提示中的 `SKU-*` 风格。
- 本地后台执行仍使用 FastAPI `BackgroundTasks`，不是外部持久化队列；这符合固定技术栈，也避免引入新基础设施。
