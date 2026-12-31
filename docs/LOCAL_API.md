# 第五部分 C · 本地回环 HTTP API

**匠之剧场 0.7.0 · 2026-12-30**　[快速安装](../README.md#快速开始) · [SQLite 工作区](DATABASE.md) · [SQLite 事务提交](SQLITE_WORKBENCH.md) · [SQLite 离线任务](OFFLINE_TASKS.md) · [持久化设计](PERSISTENCE.md) · [安全约定](../SECURITY.md)

0.7.0 交付 **5C：本地回环 HTTP API**。服务在一个已由宿主打开的 SQLite 工作区上启动，固定工作区文件，默认只监听 `127.0.0.1`。它复用 5A/5B 的单镜、预览、条件提交、幂等回执和任务账本，不重新实现业务规则，不引入新运行依赖。

**它不是对外开放的服务、MCP 工具或模型批准接口。** 不提供任意 SQL、任意路径、媒体根参数、上传、扣费或外部生成；不设有 Cookie、CORS 或跨域写入。5A 文件模式和 5B 的 CLI/Python 接口保持兼容。

## 1. 启动与身份

```bash
# 生成令牌并只保存在本地文件；不要提交它，也不要把它写进命令日志
python -c "import secrets,pathlib; pathlib.Path('output/studio/api.token').write_text(secrets.token_urlsafe(32), encoding='utf-8')"
jiang api serve output/studio/workspace.sqlite --port 8765 --token-file output/studio/api.token
```

也可用环境变量 `JIANG_API_TOKEN` 提供令牌；`--token-file` 优先。令牌至少 16 个非空白字符。服务只打印监听地址，不回显令牌。

每个 `/v1` 请求必须带：

```http
Authorization: Bearer <token>
```

服务只允许回环 IP 监听（`127.0.0.1` 或 `::1`），并逐请求检查：

- **Host** 必须是绑定的回环主机和端口（也接受 `localhost` 的等价回环 Host）；
- **Origin** 若有，必须是同源的 `http://127.0.0.1:<端口>` 或 `http://localhost:<端口>`；
- **Sec-Fetch-Site** 若有，只接受 `same-origin` 或 `none`；
- 缺失或错误令牌返回 `401`，错误 Host/来源返回 `403`。令牌比较使用常量时间比较，响应不包含令牌。

## 2. 接口

所有路径都以 `/v1` 开头；错误响应统一为：

```json
{"error": {"code": "conflict", "message": "..."}}
```

请求体只接受 `application/json`，上限 4 MiB，超过上限返回 `413`；未知字段不写库，所有数据仍由原 Pydantic 契约和领域重放校验。

| 方法与路径 | 用途 |
|---|---|
| `GET /v1/health` | 健康检查与程序版本；仍需令牌。 |
| `GET /v1/workspace` | 工作区实例、数量、结构版本和文件字节数摘要；不返回路径。 |
| `GET /v1/projects` | 项目 `id/title/pinned/created_at/updated_at`；**不返回剧本、备注或参数**。 |
| `GET /v1/projects/{project_id}/books` | 该项目关联的导演本摘要。 |
| `GET /v1/projects/{project_id}/books/{book_id}/shots/{shot_id}` | 当前版本的 `ShotView`；可命中 5B.3 投影，缺失时完整重放。 |
| `POST /v1/projects/{project_id}/books/{book_id}/previews` | 请求体为 `DirectorSheet`，返回 `ChangePreview`；不写库，过期版本返回 `409`。 |
| `POST /v1/projects/{project_id}/books/{book_id}/apply` | 请求体 `{"preview": <ChangePreview>, "operation_id": "..."}`；只有服务宿主注入受信确认回调时可用，复用 5B.2 条件提交与幂等回执。**CLI `api serve` 未配置确认回调，因此返回 `403`**。 |
| `GET /v1/tasks?project_id=...&status=...` | 任务列表，可按项目和状态过滤。 |
| `POST /v1/tasks` | 请求体 `{"project_id": "...", "book_id": "...", "type": "media-check"}`，创建排队任务。 |
| `GET /v1/tasks/{task_id}` | 任务与尝试摘要；不返回执行令牌。 |
| `GET /v1/tasks/{task_id}/result?attempt=N` | 最近或指定尝试的结果 JSON；没有结果返回 `404`。 |
| `POST /v1/tasks/{task_id}/cancel` | 取消排队或运行中的任务。 |
| `POST /v1/tasks/{task_id}/retry` | 把失败/已取消任务重新排队，保留旧尝试。 |

`POST /v1/tasks` 只创建任务，**不提供 `run` 或媒体根参数**。媒体清单校验仍需由宿主/用户在 CLI 或 Python 中以显式本地根执行 `jiang workspace task run` 或 `run_media_check_task`。因此 API 不能借请求参数越过工作区选择或扫描任意目录。

`apply` 的受信确认回调由宿主构造 `LocalApiServer(..., confirm=...)` 或 `SqliteWorkbench(..., confirm=...)` 注入；HTTP 请求和 JSON 字段不能提供批准身份。请求体中的 `operation_id` 是幂等键，不是批准凭证。

### PowerShell 示例

```powershell
$token = (Get-Content -Raw output/studio/api.token).Trim()
$headers = @{ Authorization = "Bearer $token" }
$base = 'http://127.0.0.1:8765'

Invoke-RestMethod -Uri "$base/v1/workspace" -Headers $headers
Invoke-RestMethod -Uri "$base/v1/projects" -Headers $headers
Invoke-RestMethod -Uri "$base/v1/projects/$projectId/books/$bookId/shots/6" -Headers $headers
```

发送 JSON 时使用 `-ContentType 'application/json' -Method Post -Body (...)`，并保持同一个 `$headers`。不要把令牌放进 URL 查询参数。

## 2.1 独立工作台入口（0.10.0）

`jiang api workbench <workspace>` 在同一回环 API 上启用固定的原生网页资源和一次性本机会话；`/v1/projects/{project_id}`、`.../books/{book_id}/history`、`.../export` 为页面读取项目剧本、摘要与 JSON 导出。网页需要 Cookie 会话与 Host/Origin 校验；网页提交还须在同一本机会话中明确接受该 `review_id`。0.11.0 另提供本机会话专用的 `agent-proposals` 提案与预览接口，详见[Agent 提案面板](AGENT_PANEL.md)；未启用 `web=True` 时不开放。未启用 `web=True` 时，原 `jiang api serve` 行为和 `apply` 的 403 保护不变。见[独立本地工作台](WORKBENCH_UI.md)。

## 3. 授权与边界

- 服务启动时只接收一个由宿主明确打开的 `WorkspaceStore`。请求不能传工作区文件、目录、项目根或媒体根；没有“打开另一个工作区”的接口。
- 项目、导演本和镜头通过完整 ID 访问；不匹配的项目/导演本关联由 `SqliteWorkbench` 拒绝。路径中含 `..`、反斜杠、空字节或无法匹配的段返回 `400`/`404`。
- 读取项目列表不会自动发送完整剧本或备注。单镜只返回该镜 `ShotView`；预览只返回领域层计算的影响范围。
- 只读查询不会写数据库；`shot` 的投影只读回退、预览的完整重放和任务结果查询都不产生写入。
- 过期版本、旧预览、已被其他执行者接管的任务和状态冲突返回 `409`；不自动把旧请求改写成新版本。
- 服务不记录请求日志或令牌；错误消息不包含堆栈、令牌或本机路径。令牌文件应放在受保护目录，活动服务应只绑定回环地址。
- 备份不包含外部媒体文件；API 也不暴露媒体目录路径。

## 4. 验收与未完成范围

验收测试见 [test_local_api.py](../tests/test_local_api.py)，覆盖：有效/缺失/错误令牌、错误 Host/Origin、`Sec-Fetch-Site`、路径穿越、只读查询无写入、剧本不泄露、预览与过期版本 `409`、未配置确认回调的 `apply` 被拒、受信回调下提交与幂等重放、任务创建/取消/重试/结果读取、执行令牌不泄露、错误请求体和部署参数校验。

0.8.0 的[只读 MCP 工具](MCP.md)另行通过 stdio 暴露项目、导演本、单镜和影响预览；0.9.0 的 [Agent Bridge](AGENT_BRIDGE.md)提供受控 MCP stdio 探测与只读调用；0.10.0 的[独立工作台](WORKBENCH_UI.md)在回环 API 上增加网页会话与确认入口。未实现：Codex/WorkBuddy 真机联调、5I 制作文档、5J 桌面发行，以及 4F 导演方案整合。5C 没有引入网络服务以外的模型、上传、媒体复制或付费能力。


0.12.0 为本机会话提供 `/v1/generation` 与 `/v1/generation/requests` 外部生成请求接口；默认类别全部禁用，只有显式配置的本地命令适配器可用。详见[外部生成](EXTERNAL_GENERATION.md)。