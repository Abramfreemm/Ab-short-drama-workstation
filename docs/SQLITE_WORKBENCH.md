# 第五部分 B.2 · SQLite 事务提交与幂等回执

**匠之剧场 0.6.4**　[快速安装](../README.md#快速开始) · [5B.1 工作区与迁移](DATABASE.md) · [SQLite 单镜投影](READ_VIEWS.md) · [SQLite 离线任务](OFFLINE_TASKS.md) · [持久化设计](PERSISTENCE.md) · [5A 统一业务服务](SERVICE.md) · [安全约定](../SECURITY.md)

0.6.2 在 5B.1 的本地工作区之上交付 **5B.2：SQLite 持久化业务服务**；0.6.3 增加了可重建的 [`shot_projections` 单镜投影](READ_VIEWS.md)，0.6.4 增加了离线任务账本。同一份[单镜视图、预览与回执规则](SERVICE.md)仍有两个存储实现：**5A 文件模式仍然可用且行为不变**；`SqliteWorkbench` 把预览、确认后的条件追加修订和回执放进一个 SQLite 事务。

**这仍不是 Web、Agent、媒体或付费生成接口。** 没有新增公开 JSON 契约，也没有改变原 `workbench` 命令。4F 导演方案整合与后续 5G–K 仍待开发；5C 回环 API 见[本地 API](LOCAL_API.md)，5D 只读 MCP 见[只读 MCP 工具](MCP.md)，5E Agent Bridge 见[桥接说明](AGENT_BRIDGE.md)，5F 网页工作台见[工作台说明](WORKBENCH_UI.md)。

## 1. 升级 0.6.1 的工作区

0.6.1 创建的数据库结构版本是 1；0.6.2 升至版本 2，加入 `operation_receipts`；0.6.3 升至版本 3，加入派生的 `shot_projections`；0.6.4 升至版本 4，加入 `workspace_tasks` 与 `task_attempts`。**旧版本程序不会静默改写你的数据库**：直接用当前程序打开旧库会提示先迁移，或改用 `restore` 恢复为新库。

```bash
jiang workspace migrate output/studio/workspace.sqlite
jiang workspace info output/studio/workspace.sqlite
```

`migrate` 做法和边界：

- 先核对完整性、外键、项目和导演历史重放，再按旧版本规则判断可升级。
- 持有写锁期间通过独立连接生成一份单文件备份；**默认**写到同目录 `workspace.sqlite.v1.backup.sqlite`，也可用 `--backup <路径>` 指定新路径；已有文件时不覆盖。
- 备份先在原地按旧结构版本核验通过，再执行迁移；所有 DDL 和版本记录在同一事务中提交，失败整体回滚。
- 已是当前版本时只打印“已是最新版本”，不再备份或改动数据库。
- **备份是迁移前副本，仍是旧结构**（例如 `.v1.backup.sqlite` 或 `.v2.backup.sqlite`）：如需恢复，用 `workspace restore` 恢复到一个新路径（恢复会把当前程序版本写入新实例，但会保留已有项目、导演版本并在必要时补齐新结构）。

## 2. SQLite 工作台：与 5A 同一套预览

`SqliteWorkbench(store, project_id, book_id, confirm=...)` 由可信宿主构造。项目使用完整 `project_id`，导演本使用完整 `book_id`；**不是文件模式中的项目代号**。构造时核对导演本已关联该项目，且项目的当前输入版本与导演本一致。

| 方法 | 权限与副作用 |
|---|---|
| `shot(shot_id)` | 只读返回当前单镜 `ShotView`，字段与 5A 相同；可命中 5B.3 投影，缺失或损坏时回退到完整重放。 |
| `preview(sheet)` | 只在内存重算，不写数据库；`review.project` 是项目完整 ID，`review.scope` 绑定实例、项目、输入版本、导演本和规则版本。 |
| `apply(preview, operation_id=...)` | 必须先配置可信 `confirm` 回调；复核当前版本，事务外等待用户确认，再在 SQLite 事务内条件提交。相同操作编号同一请求返回原回执。 |
| `operation(operation_id)` | 按当前工作区实例、项目检索已提交回执；未找到返回 `None`。不依赖已读版本或已存在的 JSON 文件。 |

预览通过 `_review` 与 5A 文件模式共用范围限制、影响计算和差异视图。采用后，新修订追加到 `director_versions`，`director_books` 版本头与新版本一起原子更新；失败不会留下半截版本或孤立回执。**没有把已提交修订写回原 JSON 导演本。**

### 命令行

```bash
jiang workspace workbench shot --project-id <项目ID> --book-id <导演本ID> output/studio/workspace.sqlite --shot 6
jiang workspace workbench preview --project-id <项目ID> --book-id <导演本ID> output/studio/workspace.sqlite --sheet output/studio/first.json --markdown -o output/studio/review.json
jiang workspace workbench apply --project-id <项目ID> --book-id <导演本ID> output/studio/workspace.sqlite --preview output/studio/review.json --operation-id first-listener-0001
jiang workspace workbench receipt --project-id <项目ID> --book-id <导演本ID> output/studio/workspace.sqlite --operation-id first-listener-0001
```

`apply` 与 5A 一样，只接受本机交互终端里输入的 `APPLY <项目ID> <预览摘要前12位>`；不支持 `--yes`、批准文件或管道输入。**`--operation-id` 由调用者在首次提交前生成，并在重试时原样沿用；它不是批准凭证。** 相同编号但请求不同会拒绝。标准输入/错误流仍须是本机终端。

### Python

```python
from pathlib import Path
from jiang_theatre.storage import WorkspaceStore
from jiang_theatre.workbench.sqlite import SqliteWorkbench

store = WorkspaceStore(Path("output/studio/workspace.sqlite"))
project_id = "<完整项目ID>"
book_id = "<完整导演本ID>"


def confirm(review):
    return review.review_id  # 仅在受信宿主中，用户看过差异并明确同意后才返回


service = SqliteWorkbench(store, project_id, book_id, confirm=confirm)
print(service.shot(6))
review = service.preview(sheet)  # DirectorSheet，由 5A / director sheet 生成
receipt = service.apply(review, operation_id="first-listener-0001")
```

## 3. 并发、重试与失效规则

- **同一父版只能有一个后继。** 写事务使用 `BEGIN IMMEDIATE`，并核对当前 `revision` 与 `head`；另一个窗口先生成了新版本，旧预览返回过期，不自动套用新父版。
- **等待确认不占锁。** `confirm` 在写事务外调用；若确认期间有其他写入，提交会被拒绝，要求重新预览或沿用已存在的同一操作回执。
- **同编号同请求幂等。** 已成功回执可直接返回，不需要再次确认，也不会新增版本；即使当前导演本后来又前进到 V3，找回 V2 回执也不会把版本退回。
- **同编号不同请求拒绝。** 操作编号绑定工作区实例、项目、导演本、请求摘要、预览、父版和结果摘要；不能复用为另一修订。
- **数据库忙或崩溃。** 数据库忙有有限等待，超时返回明确错误；在版本、头、回执等写入前强制退出后，原版本和现版保持一致。新操作重试前应以原 `operation_id` 查询，无回执再重新预览和确认。
- **数据库不保证自然语言的绝对语义。** SQLite 外键、触发器、版本头和重放校验共同保证引用与结构；业务重放（3F）仍然是必需的。

### 备份、恢复与实例

`backup` 包含 `operation_receipts`。`restore` 生成新的工作区实例 ID；此前实例的预览、审批和操作编号不能在恢复后的工作区使用，也不会自动继承。恢复后的数据库可以正常执行新的预览、确认与提交。旧工作区、旧备份都不变。

## 4. 数据与兼容范围

新增数据结构是 v2 中的 `operation_receipts`：主键 `(instance_id, project_id, operation_id)`，绑定导演本、请求摘要、预览、父版、新版本和已校验的回执 JSON。触发器禁止改写或删除回执，并以外键连接真实导演版本。回执本身不提供权限，也不能代替新的确认。

- 不新增运行依赖，不新增公开 JSON Schema；`ShotView`、`ChangePreview`、`CommitReceipt` 仍为既有 1.0 契约。
- `workbench` 的命令和文件锁行为保持不变；`workspace` 原有命令除版本与结构迁移外保持兼容。
- 单镜投影属于 5B.3，见[SQLite 单镜投影](READ_VIEWS.md)；任务、媒体和全文检索仍不属于 5B.2–3。
- 5B.1 原计划“旧库自动升级”未在 0.6.2 实现为“无提示打开旧库”：必须先运行 `workspace migrate`，或在恢复时创建新实例；旧程序打不开新结构也属预期保护。

[提交验收测试](../tests/test_workbench_sqlite.py) · [投影验收测试](../tests/test_workbench_sqlite_index.py) · [工作区与 CLI 测试](../tests/test_workspace_cli.py) · [路线图](ROADMAP.md) · [迁移说明](MIGRATION.md)
