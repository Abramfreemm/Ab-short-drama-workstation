# 第五部分 F · 独立本地工作台

**匠之剧场 0.10.0 · 2026-12-30**　[快速安装](../README.md#快速开始) · [本地 API](LOCAL_API.md) · [统一业务服务](SERVICE.md) · [SQLite 工作区](SQLITE_WORKBENCH.md) · [路线图](ROADMAP.md) · [安全约定](../SECURITY.md)

0.10.0 交付 **5F 独立工作台的首个本地网页版**。它由 `jiang api workbench` 启动，只监听回环地址，使用现有 `WorkspaceStore`、`SqliteWorkbench`、`DirectorSheet`、`ChangePreview`、`CommitReceipt`，不增加 JS 框架、构建链、CDN 或模型调用。页面与会话脚本随 Python 包发布，离线也能打开。

## 1. 启动

```bash
jiang api workbench output/studio/workspace.sqlite --port 8765 --token-file output/studio/api.token
# 按输出的 http://127.0.0.1:<port>/?session=... 打开浏览器
```

`/?session=...` 是本进程生成、只显示一次的本机会话令牌；登录后写入 `HttpOnly; SameSite=Strict` Cookie，地址栏会清理 query。不要把令牌写入仓库或日志。浏览器必须主动访问该页面；未登录时只显示登录页，静态资源与 `/v1` 数据接口受会话保护，服务仍然只允许回环 Host 与同源请求。

现有 `jiang api serve` 保持原行为：没有网页工作台和受信确认回调，`apply` 返回 `403`。只有 `jiang api workbench` 将确认入口开启；即使网页登录，提交仍需服务端一次性确认，并由本机请求明确确认该 `review_id`。

## 2. 工作流程

| 操作 | 结果 | 是否写库 |
|---|---|---|
| 选择项目、导演本 | 读取项目剧本、导演本版本与当前状态 | 否 |
| 读取单镜 | 显示单镜的时码、景别、角度、运动、图音与原文片 | 否 |
| 输入单镜修订、加锁或解锁 | 调用现有 `preview_shot_change` 影响分析 | 否 |
| 预览恢复 | 使用历史版本号发起可审阅的恢复提案 | 否 |
| 确认并写入 | 在浏览器提示框确认；POST 带同一 `review_id` 与一次性 `operation_id` | 是，原子追加导演版本 |
| 历史 | 列出基线及每次修订的动作、理由、镜数和版本摘要 | 否 |
| 导出 | 下载项目库或导演本 JSON；文件由浏览器本地保存 | 否 |

界面还提供键盘焦点、跳过导航链接、状态栏、加载/错误/冲突提示、可重试的提示和关闭调色板；缺少会话、过期版本或并发改变时显示明确原因，不自动重试写入。

## 3. 编辑范围与安全边界

- 这版工作台一次只允许单镜摄影修订、加锁、解锁或恢复；字段和枚举来自现有 `ShotEdit` 与摄影模型。不提供批量编辑、自由 JSON 编辑、删除、任意 SQL、媒体根、上传、付费提交或模型批准。
- 项目剧本、导演历史与导出数据按当前工作区固定；工作区路径只能由启动命令指定，浏览器不能更换工作区或路径。
- `review_id` 是预览摘要，不是批准令牌；`operation_id` 是幂等键。网页提交只能在当前网页会话里确认，服务端确认与具体操作绑定并消费一次；失败/过期返回 `409` 并保留当前导演版本。
- 静态资源使用固定白名单，禁止任意文件名、路径穿越、内联脚本与远程脚本。页面不读取或继承任何模型凭据。
- 未启用 AI 也能读取、编辑、预览、恢复和导出；这是 5F 的本地只读/单目标确认切片，不包含 5G 的对话面板。

## 4. 接口补充（0.10.0）

在 `/v1` 适配器新增：`GET /v1/projects/{project_id}`（只返回该项目完整 `Project` JSON）、`GET /v1/projects/{project_id}/books/{book_id}/history`（摘要列表）、`GET /v1/projects/{project_id}/books/{book_id}/export`（完整 `DirectorBook` JSON）。这些是网页工作台所需的适配器视图，不新增公开领域 JSON Schema；身份、路径和状态码仍由现有回环 API 校验。网页的登录、静态文件与一次性确认只在 `web=True` 时启用。

## 5. 验收

- API/HTTP 测试：启动独立 `LocalApiServer(web=True)`，验证登录 Cookie、Host/Origin、未登录拒绝、项目/剧本/历史/导出读取不写库、预览不写库、无 `confirm_review` 保护、确认后 `apply`、幂等重放和过期冲突。
- 浏览器验收：使用本机 Chrome（临时 ignored 测试脚本）。静态登录页不请求受 Cookie 保护的 CSS；登录 API 接受纯文本令牌，避免浏览器扩展改写 JSON。，完成打开 `?session`、会话登录、读取剧本与单镜、读取历史、生成影响预览、在浏览器确认、读取本机 `CommitReceipt`；截图在本地验证目录，不进入仓库或发行包。
- Python 全量回归与官方 Wheel 回归按项目流程执行；未安装第三方 JS 运行时或 CDN。

## 6. 未完成范围

5G 内置 Agent 面板、5H 外部生成适配、5I 制作文档/Office 导出、5J Windows 桌面安装器、5K 可选 DSH 插件、4F 导演方案整合及 Codex/WorkBuddy 真机联调仍待开发。网页工作台不是桌面安装器，也不提供网络部署或多人协作。


0.12.0 的工作台外部生成页签只在本机会话显式授权时提交；默认禁用所有外部生成适配器，见[外部生成](EXTERNAL_GENERATION.md)。