# 第五部分 G · 内置 Agent 提案面板

**匠之剧场 0.11.0 · 2026-12-30**　[快速安装](../README.md#快速开始) · [独立工作台](WORKBENCH_UI.md) · [本地 API](LOCAL_API.md) · [Agent Bridge](AGENT_BRIDGE.md) · [路线图](ROADMAP.md) · [安全约定](../SECURITY.md)

0.11.0 交付 **5G Agent 提案面板的首个小切片**。工作台用户可以明确勾选一个镜头的上下文，交给宿主显式配置的本地命令生成提案，再查看影响预览、选择确认、拒绝或中断。提案与确认分离：拒绝或中断不会改变当前导演版本，确认仍必须经过现有 `preview → review_id → 一次性本机确认 → apply` 链路。

面板默认不配置 Agent，也不需要任何 `OPENAI_API_KEY`、模型账号或网络服务；未配置时状态明确显示 `not_configured`，不会抓取宿主凭据或伪造模型结果。

## 1. 启动

```bash
jiang api workbench output/studio/workspace.sqlite --port 8765 --token-file output/studio/api.token
```

打开启动输出中的 `http://127.0.0.1:<port>/?session=...` 本机会话地址，选择项目和导演本，在“Agent 提案”页先读取一个镜头并勾选要发送的内容。

如需接入一个明确信任的提案命令，由宿主在启动时显式提供：

```bash
jiang api workbench output/studio/workspace.sqlite --token-file output/studio/api.token \
  --agent-command <本机命令> -- <命令参数...>
```

命令通过标准输入读取一个 JSON 对象（`instruction` 与 `selected_context`），标准输出返回一个 JSON 提案对象。它不是自动接入 Codex/WorkBuddy 的登录桥；不会读取、转发或继承模型令牌。未提供 `--agent-command` 时，面板保持未配置状态。

## 2. 上下文与提案格式

用户每次只分享所选单镜：

- 默认包括单镜标识、场次、景别、角度、运动、时长、主体、原文片段和本镜时码；
- 是否包括原条分镜片段、时码、图音引用摘要由页面复选框明确决定；
- 不发送整份剧本、其他镜头、历史或宿主凭据。

受控命令返回的结构化提案只能包含单镜摄影修改字段：`size`、`angle`、`movement`、`duration_ms`、`subject_kind`、`subject_name`、`reason`、`summary`。字段由现有 Pydantic 契约校验；提案不能携带 `operation_id`、批准凭证、锁定或恢复指令。命令失败、超时、超限或非法输出进入 `error`；用户中断进入 `cancelled`。

提案状态是进程内临时的：重启服务后未结束提案消失；用户拒绝/中断的提案不再可确认。它不能代替唯一权威的导演历史。

## 3. 审查与确认

- 提案生成后状态为 `ready`，显示影响预览；可以“拒绝提案”，提案状态变为 `rejected` 且导演本不变；中断发生在状态机与命令层，网络或进程外部已产生的副作用需另行核对。
- “转到预览并人工确认”把同一预览送入工作台既有预览面板；仍需页面提示确认，服务端按 `review_id` 和 `operation_id` 绑定并消费一次。
- “中断当前提案”可停止运行中的命令；中断或拒绝后不再允许确认。
- 提案列表和状态是该本机 API 进程内的临时数据，不增加到 SQLite schema；不会自动提交、回滚、上传或扣费。

## 4. 实际验收

- 后端/HTTP 测试见 [test_agent_panel.py](../tests/test_agent_panel.py)：上下文最小化、未配置、内置命令提案、预览、拒绝、取消、超时、非法字段/命令输入、宿主环境隔离、失败/拒绝不写导演本。
- 真实 Chrome 验收：在本机 Chrome 打开 `?session` 会话，选择镜头，在 Agent 页签确认请求生成提案、状态为 `ready`，确认按钮转为可用；未配置的状态另行验证。浏览器确认的提案需再转回现有预览面板，页面按钮本身不直接写库。
- 原有 5F 浏览器、5C API、5D MCP、5E Agent Bridge 和 5B 持久化测试继续回归；浏览器验收脚本和截图只位于本地 ignored 目录，不进入仓库或发行包。

## 5. 未完成范围

5G 首切片提供显式本地命令适配和临时提案状态，**不是完整的内置模型聊天服务**：不抓取宿主登录、不提供模型 API 密钥管理、不做网络生成。5H 外部生成在 0.12.0 单独交付；5I 制作文档、5J Windows 桌面安装器、5K 可选 DSH 插件、4F 导演方案整合，以及 Codex/WorkBuddy 真机联调仍待开发。
