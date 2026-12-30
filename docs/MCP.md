# 第五部分 D · 只读 MCP stdio 工具

**匠之剧场 0.8.0 · 2026-12-30**　[快速安装](../README.md#快速开始) · [本地回环 API](LOCAL_API.md) · [单镜投影](READ_VIEWS.md) · [持久化设计](PERSISTENCE.md) · [安全约定](../SECURITY.md)

0.8.0 交付 **5D：外部 Agent 工具**。`jiang mcp serve <workspace.sqlite>` 在标准输入/输出上运行 MCP JSON-RPC 2.0 服务器，向外部 Agent 客户端暴露四个只读工具：项目列表、导演本列表、单镜视图和影响预览。服务固定一个由启动命令指定的 SQLite 工作区，不新增运行依赖，不监听网络端口，也不写导演本。

**这不是提交或批准接口。** 工具列表中没有 `apply`、文件读写、任意 SQL、shell、媒体根、任务执行或外部生成工具；模型不能通过工具参数绕过用户在工作台中的确认。

## 1. 启动与 MCP 客户端配置

```bash
jiang mcp serve output/studio/workspace.sqlite
```

stdio 是唯一传输方式；程序启动后不会向标准输出打印日志。客户端配置示例：

```json
{
  "mcpServers": {
    "jiang-theatre": {
      "command": "jiang",
      "args": ["mcp", "serve", "output/studio/workspace.sqlite"]
    }
  }
}
```

开发环境或尚未把 `jiang` 放入 PATH 时，可用：

```json
{
  "mcpServers": {
    "jiang-theatre": {
      "command": "python",
      "args": ["-m", "jiang_theatre.cli", "mcp", "serve", "output/studio/workspace.sqlite"]
    }
  }
}
```

服务实现 MCP 的 `initialize`、`notifications/initialized`、`ping`、`tools/list` 和 `tools/call`，支持协议版本 `2024-11-05`、`2025-03-26`、`2025-06-18`。客户端收到 `initialize` 结果后再发送 `tools/list`；未初始化时调用工具返回 `-32002`。服务器只声明 `tools` 能力，不声明 resources、prompts 或 sampling。

## 2. 工具

| 工具 | 输入 | 结果 |
|---|---|---|
| `list_projects` | `{}` | 项目 `id/title/pinned/created_at/updated_at`；不返回剧本、备注或参数。 |
| `list_books` | `project_id` | 该项目的导演本摘要：`book_id/project_id/revision/head`。 |
| `get_shot` | `project_id`、`book_id`、`shot_id` | 当前导演版本的 `ShotView`；可命中 5B.3 投影，缺失时完整重放。 |
| `preview_shot_change` | `project_id`、`book_id`、`sheet` | 5A `DirectorSheet` 输入，返回 `ChangePreview`；只计算，不写数据库。 |

工具输入 Schema 在 `tools/list` 中声明，并对额外字段设置 `additionalProperties: false`。项目 ID 要求 32 位小写十六进制，导演本 ID 要求 64 位小写十六进制，镜号和修订字段继续由原领域/Pydantic 契约验证。`preview_shot_change` 仍只接受 5A 支持的单镜摄影修订、加锁、解锁或恢复；其他字段或会改动媒体/布局的请求被拒绝。

工具结果以 MCP `content` 文本 JSON 和 `structuredContent` 返回；工具执行错误返回 `isError: true`，未知工具和参数结构错误返回 JSON-RPC 错误。成功调用不会写项目、导演本、投影或任务表。

`preview_shot_change` 返回的 `review_id` **只是预览摘要，不是批准凭证**。用户要在本地工作台或受信 CLI 中确认后，才能通过 5A/5B 的 `apply` 路径采用。

## 3. 安全边界

- 进程由受信客户端启动，工作区路径由命令行参数固定；工具参数不能选择另一个工作区、目录或媒体根。
- 只提供只读工具；没有任意文件、SQL、shell、提交、任务运行或外部生成入口。
- 工具只返回必要摘要、单镜或预览，不返回完整剧本、长期聊天记录或密钥。Project 列表不返回 script/notes。
- 服务不监听网络，不使用浏览器 Cookie/Origin 机制，不读取或写入模型凭据；stdout 只承载 JSON-RPC，错误诊断走 stderr/进程退出。
- 模型可以建议修改，但不能通过 MCP 工具完成批准或提交。工作区所有者仍需明确调用本地确认流程。

## 4. 实际客户端验收

验收测试见 [test_mcp_server.py](../tests/test_mcp_server.py)。测试启动独立子进程执行 `python -m jiang_theatre.cli mcp serve <workspace.sqlite>`，通过标准输入输出完成：

1. `initialize` 并读取服务器版本、协议版本与 `tools` 能力；
2. 发送 `notifications/initialized`；
3. `tools/list` 发现四个工具及其只读注解、输入 Schema；
4. 调用项目列表、导演本列表、单镜和影响预览，并核对空查询不写库；
5. 尝试未声明的 `apply` 工具、额外 `path` 参数和非法项目 ID，均被拒绝。

另测试未初始化调用、未知方法、错误参数和解析错误。验收不依赖额外 MCP SDK；但客户端是独立的 stdio JSON-RPC 进程。

## 5. 未完成范围

0.9.0 的[Agent Bridge](AGENT_BRIDGE.md)通过 MCP stdio 做受控发现、只读调用与超时/取消；Codex/WorkBuddy 真机联调、5F 独立工作台、5G 内置 Agent 面板、5H 外部生成适配、5I 制作文档、5J 桌面发行、5K 可选 DSH 插件及 4F 导演方案整合仍未实现。本阶段没有网络监听、模型调用、媒体上传、付费生成或导演本写入工具。
