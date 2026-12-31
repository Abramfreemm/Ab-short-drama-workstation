# 第五部分 B.4 · SQLite 离线任务与媒体清单

**匠之剧场 0.6.4 · 2026-12-30**　[快速安装](../README.md#快速开始) · [SQLite 工作区](DATABASE.md) · [SQLite 事务提交](SQLITE_WORKBENCH.md) · [单镜投影](READ_VIEWS.md) · [持久化设计](PERSISTENCE.md) · [安全约定](../SECURITY.md)

0.6.4 交付 **5B.4：一个真实离线任务、媒体清单和恢复演练**。工作区新增 SQLite 任务账本，首个任务类型为 `media-check`：以一个固定导演版本和现有 `MediaManifest` 为依据，核对调用者显式提供的本地媒体目录，输出逐项检查报告。任务可排队、领取、执行、失败、取消、重试和按租约恢复；不会调用模型、访问网络、复制或上传媒体，也不产生付费提交。

## 1. 任务账本

数据库结构升至 **v4**，新增两张表：

| 表 | 作用 |
|---|---|
| `workspace_tasks` | 当前任务：项目、导演本、固定版本号与版本头、任务类型、输入摘要、状态、尝试次数、租约和输入时间。 |
| `task_attempts` | 每次领取的执行记录：尝试号、执行令牌、开始/结束时间、状态、结果 JSON 与摘要、错误。 |

任务以 `(task_id)` 标识，绑定创建时的 `book_id + revision + head` 和 `input_digest`。之后导演本继续前进不会改变旧任务的目标版本；任务运行时会核对版本头仍然存在。任务输入字段不可改写，任务不可删除；已结束尝试的结果不可改写或删除。

### 状态与并发规则

```text
queued → running → succeeded
                 ├→ failed
                 └→ cancelled
failed / cancelled → retry → queued
```

- **领取** `claim_task` 使用写事务和条件更新，只允许领取排队任务或租约已过期的运行中任务；同时只有一个执行者获得当前尝试。
- **租约** 领取时设置有限 `lease_until_ms` 和随机 `worker_token`。过期后另一执行者可以接管；旧尝试被记为失败“执行租约已过期”，旧令牌不能完成或改写后继。
- **完成** `finish_task` 只允许当前令牌、当前尝试和未过期租约写入；成功和失败都只写入一次。
- **取消** 可取消排队或运行中的任务。取消运行中的任务会使当前尝试变成 `cancelled`，之后旧执行者的完成请求被拒绝。
- **重试** 只接受失败或已取消任务；保留原尝试及结果，追加新的尝试号。
- **恢复** 进程崩溃后，租约到期即可重新领取；备份/恢复保留任务与尝试账本，不会自动重新执行已完成任务。

## 2. 媒体清单与 `media-check`

`media-check` 不另建一份媒体主表。权威媒体清单仍是 3E `MediaManifest`，已嵌入 `DirectorBook.base.manifest` 的清单和当前修订版本的 `Timeline.required_files()`。这避免两份清单互相漂移。

任务报告（结果 JSON，内部应用输出，不是新的交换契约）包含：

- 任务、项目、导演本、固定修订号与版本头；
- 是否有资产包媒体清单及其摘要；
- `missing_requirements`：当前导演版本仍有未列清单的参考需求；
- 当前版本实际使用的文件列表：相对路径、卡号、卡修订号、类型、摘要、大小、`status` 与诊断；
- `root_error`，以及总体 `ok`。

执行时只读取调用者显式给出的 `--media-root`，不把该本机路径写入数据库或报告。每项检查复用 [production_files](../src/jiang_theatre/production_files.py) 的路径安全、容器与大小/摘要核验。报告中的 `ok` 要求根目录可用、没有未列清单的需求，且所有必需文件状态为 `ok`。缺少清单或媒体不齐时任务以 `failed` 结束并保留诊断报告，不删除或替换任何文件。

## 3. 命令行

```bash
jiang workspace task create --project-id <项目ID> --book-id <导演本ID> output/studio/workspace.sqlite
jiang workspace task list --project-id <项目ID> output/studio/workspace.sqlite
jiang workspace task show --task-id <任务ID> output/studio/workspace.sqlite
jiang workspace task run --task-id <任务ID> --media-root <本地媒体目录> output/studio/workspace.sqlite
jiang workspace task result --task-id <任务ID> output/studio/workspace.sqlite
jiang workspace task cancel --task-id <任务ID> output/studio/workspace.sqlite
jiang workspace task retry --task-id <任务ID> output/studio/workspace.sqlite
```

- `run` 成功时退出 0；任务失败或执行被取消时退出 2，但任务与结果仍保留；`show` 不显示执行令牌。
- `result` 默认读取最近一次有结果的尝试，也可用 `--attempt N` 读取旧尝试。没有结果时退出 2。
- `create` 默认任务类型为 `media-check`；当前只支持该类型。
- `task list --status ...` 可按 `queued`、`running`、`succeeded`、`failed`、`cancelled` 过滤。
- `workspace info` 同时显示任务总数。

Python 入口：

```python
from pathlib import Path
from jiang_theatre.storage import WorkspaceStore
from jiang_theatre.workbench.tasks import run_media_check_task

store = WorkspaceStore(Path("output/studio/workspace.sqlite"))
task = store.create_task(project_id, book_id)
done = run_media_check_task(store, task.task_id, Path("my-local-references"))
print(done.status, store.task_result(task.task_id))
```

低层还提供 `claim_task`、`finish_task`、`cancel_task`、`retry_task`、`task_attempts` 和 `task_result`；宿主可自行执行任务并遵守令牌与租约规则。

## 4. 备份、恢复演练和缺件诊断

1. 先执行 `workspace backup`。数据库备份包含任务、尝试结果和参考的导演版本，但**不包含外部媒体文件**；外部媒体目录需要另行备份或由用户自行保留。
2. 用 `workspace restore` 恢复为新实例；任务账本和历史结果随库保留，但旧实例的审批和操作编号仍按 5B.2 规则隔离开。
3. 在恢复出的新工作区中，用显式 `--media-root` 运行一个新的 `media-check` 任务（旧的成功任务只代表旧状态，不会自动重跑）。缺文件、摘要不符、目录不可用或清单仍有未列需求都会列在结果中。
4. 修复媒体后用 `task retry` 重新排队（仅限失败/已取消任务）或新建任务。旧尝试保留，旧结果不被覆盖。

这是一次“先恢复数据库，再核对媒体”的离线恢复演练；不涉及远端生成、上传、扣费或供应商幂等性。

## 5. 边界与验收

本阶段（0.6.4）没有增加 HTTP/MCP/界面、后台常驻调度器、外部媒体托管服务或付费提交；5A 文件模式、5B.1–3 行为保持兼容。0.7.0/0.8.0 的 API/MCP 只读适配器另行加入，不执行任务。任务结果不是公开 JSON 交换契约，不改变现有 37 份 Schema。

验收测试见 [test_workspace_tasks.py](../tests/test_workspace_tasks.py)，覆盖任务生命周期、媒体清单成功与缺件诊断、根目录不可用、尝试历史保留、租约过期接管、旧执行者拒绝、取消运行/排队任务、重试、并发领取、篡改核验、固定旧版本、备份恢复、v3 → v4 迁移，以及 CLI 成功/失败/结果查询。

0.7.0 的[本地回环 API](LOCAL_API.md)开放了任务列表、创建、取消、重试和结果查询，但不接受媒体根参数，也不执行任务；媒体校验仍需宿主显式运行。0.8.0 的[只读 MCP 工具](MCP.md)只暴露只读查询和影响预览，不执行任务；0.9.0 的 [Agent Bridge](AGENT_BRIDGE.md)只做受控 MCP 只读调用。仍未实现：Codex/WorkBuddy 真机联调、5I 制作文档及 4F 导演方案整合。[持久化设计](PERSISTENCE.md)保留了后续阶段的隔离要求。


0.12.0 的外部生成适配器使用单独的 `generation_requests` 请求账本，不复用离线 `media-check` 任务，也不会自动重试付费提交；见[外部生成](EXTERNAL_GENERATION.md)。