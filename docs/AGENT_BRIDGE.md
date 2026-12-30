# 第五部分 E · Agent Bridge（受控 MCP stdio）

**匠之剧场 0.9.0 · 2026-12-30**　[快速安装](../README.md#快速开始) · [只读 MCP 工具](MCP.md) · [本地回环 API](LOCAL_API.md) · [路线图](ROADMAP.md) · [安全约定](../SECURITY.md)

0.9.0 交付 **5E Agent Bridge 的首个小切片**：由受信宿主显式提供一个本地 MCP stdio 服务命令，桥接器完成 MCP 初始化、只读工具发现、受控调用、超时、取消和错误降级。桥接器不发起模型调用、不打开网络传输、不读取宿主登录信息或令牌，也不把 MCP 提案转化为导演提交。

## 1. 已完成与边界

| 能力 | 状态 |
|---|---|
| 显式配置本地 stdio 服务（命令、参数、工作目录、受控环境变量） | 已完成 |
| MCP `initialize`、`notifications/initialized`、`tools/list`、`tools/call` | 已完成 |
| 只接受只读工具 `list_projects`、`list_books`、`get_shot`、`preview_shot_change` | 已完成 |
| 拒绝未发现工具、未声明参数、非只读注解、非对象结果 | 已完成 |
| 调用超时、子进程树终止与取消后的关闭状态 | 已完成 |
| 子进程只接收显式环境，不继承宿主令牌/登录环境 | 已完成 |
| CLI `jiang agent describe` / `probe` | 已完成 |
| Codex 正式客户端联调 | **未完成**：当前环境未安装 `codex`，没有可核验的官方客户端执行记录 |
| WorkBuddy 正式客户端联调 | **未完成**：当前环境未安装 `workbuddy` CLI，只核对了其公开文档 |
| 模型会话、审批转发、任务执行、外部生成 | 未在 5E 实现；提交仍由 5A/5B 的受信确认流程处理 |

**厂商公开接口依据**（2026-12-30 核对）：

- OpenAI Codex 文档说明支持 STDIO MCP servers，配置位于 `~/.codex/config.toml` 或受信项目的 `.codex/config.toml`，也可用 `codex mcp` 管理：[Codex MCP](https://developers.openai.com/codex/mcp)。
- WorkBuddy IDE 5.0+ 支持 stdio、Streamable HTTP、SSE，用户级配置为 `~/.codebuddy/mcp.json`，格式是 `mcpServers` 对象：[WorkBuddy MCP](https://www.workbuddy.ai/docs/zh/ide/User-guide/MCP)。
- WorkBuddy Code Agent SDK（Preview）说明支持 stdio/HTTP/SSE，可通过 `mcpServers` 或 MCP 配置文件接入：[CodeBuddy SDK MCP](https://www.codebuddy.cn/docs/cli/sdk-mcp)。

以上是产品文档核对，不等于本机已运行对应客户端；0.9.0 不声称已完成 Codex/WorkBuddy 真机联调。

## 2. 启动与配置

宿主应自行提供可执行文件、参数、工作目录和必要环境，不能从模型输出或剧本文本读取命令。例如接入本仓库自己的只读 MCP 服务：

```bash
jiang agent probe --env PYTHONPATH=src --call list_projects='{}' --call list_books='{"project_id":"<项目ID>"}' -- python -m jiang_theatre.cli mcp serve output/studio/workspace.sqlite
```

`--` 之后的内容是受信宿主选定的 MCP 服务命令；桥接器只向子进程传递 `--env` 显式给出的环境变量，不自动继承父进程的 `OPENAI_API_KEY`、`CODEBUDDY_API_KEY` 或其他令牌。

Codex 侧可参考其公开配置格式，在 `~/.codex/config.toml` 中登记由宿主提供的服务器（不是桥接器自动生成或修改）：

```toml
[mcp_servers.jiang-theatre]
command = "jiang"
args = ["mcp", "serve", "output/studio/workspace.sqlite"]
```

WorkBuddy IDE 侧可参考其公开配置格式（用户级 `~/.codebuddy/mcp.json`）：

```json
{
  "mcpServers": {
    "jiang-theatre": {
      "type": "stdio",
      "command": "jiang",
      "args": ["mcp", "serve", "output/studio/workspace.sqlite"]
    }
  }
}
```

配置位置和客户端版本支持由对应产品决定；不要把令牌写进仓库。

## 3. 调用、超时、取消与降级

- `AgentBridge(config).start()` 启动配置的进程并初始化；若服务未声明 `tools` 能力，返回 `unsupported`；若工具没有只读注解，跳过或拒绝。
- `bridge.call(name, arguments, timeout=...)` 只允许已发现且在白名单的只读工具；`apply`、`shell`、文件工具、未知工具及额外参数返回 `unsupported` 或 `error`。
- 响应超过 `timeout` 返回 `timeout` 并关闭进程树；调用 `cancel()` 后当前连接关闭，后续调用返回 `closed`，不能悄悄重试或复用旧结果。
- 超过单行 4 MiB 的响应、非 JSON 结果、MCP 错误码和方法不支持，均降级为结构化状态 `error`/`unsupported`/`legacy`，不泄露堆栈或令牌。
- `bridge.call` 不会自动写入导演本；`preview_shot_change` 返回的 `review_id` 只是预览摘要，不是批准凭证。提交仍须由用户在 5A/5B 工作台确认。

## 4. 实际验收

- 使用本仓库 0.8.0 的 `jiang mcp serve` 作为独立子进程 MCP 服务，验证完整的 `initialize → initialized → tools/list → tools/call` 流程。
- 验证只读工具清单、项目/导演本/单镜/影响预览调用、空查询与预览不写数据库。
- 验证未声明工具 `apply`、额外 `cwd` 参数、非只读服务、异常返回、超时、取消和未配置宿主时的结构化降级。
- 验证子进程环境不继承 `OPENAI_API_KEY` 等宿主凭据，且未配置可执行文件时 `describe` 不读取任何登录信息。
- 验证 CLI `jiang agent describe` 与 `jiang agent probe` 的机器可读返回和退出码。

测试见 [test_agent_bridge.py](../tests/test_agent_bridge.py)。若当前机器没有 Codex/WorkBuddy 可执行文件，测试只通过结构化状态记录“未配置/不可用”，不会伪造它们的能力发现或真机结果。

## 5. 未完成范围

Codex/WorkBuddy 真机联调、模型会话与多轮任务、5G 内置 Agent 提案面板见[说明](AGENT_PANEL.md)，审批转发、外部生成、5G 内置 Agent 提案面板见[说明](AGENT_PANEL.md)，5H 外部生成适配、5I 制作文档、5J 桌面发行、5K 可选 DSH 插件及 4F 导演方案整合仍未实现。5E 不抓取宿主令牌、不假定可复用登录、不发起付费调用。
