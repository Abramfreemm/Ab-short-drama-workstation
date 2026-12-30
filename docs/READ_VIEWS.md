# 第五部分 B.3 · SQLite 单镜投影与可失效索引

**匠之剧场 0.6.3 · 2026-12-30**　[快速安装](../README.md#快速开始) · [工作区与迁移](DATABASE.md) · [SQLite 事务提交](SQLITE_WORKBENCH.md) · [持久化设计](PERSISTENCE.md) · [路线图](ROADMAP.md) · [安全约定](../SECURITY.md)

0.6.3 交付 **5B.3：经测量加入可重建的单镜投影**。`SqliteWorkbench.shot` 可以在已有投影时直接读取该镜的 `ShotView`，避免每次重读并重放整份导演历史；投影缺失、过期或损坏时仍回退到权威导演本。**投影不是新的正式来源**，预览、确认和提交始终重新核对完整领域数据。

本版不新增公开 JSON 契约、运行依赖或 HTTP/MCP/界面；5B.4 的任务与媒体清单在 0.6.4、5C 的本地 API 在 0.7.0、5D 的只读 MCP 工具在 0.8.0 另行加入。5A 文件模式与 5B.2 的事务提交行为保持不变。

## 1. 数据结构与边界

SQLite 结构升至版本 3，新增派生表 `shot_projections`，主键为：

```text
(book_id, head, rules_version, projection_version, shot_id)
```

每条记录保存该镜的 `ShotView` JSON（1.0 契约），并由外键关联真实的导演本与版本头。`projection_version` 当前为 `1.0`；当 `ShotView` 结构或投影规则改变时应提升该值，旧值不会再被命中。

| 项目 | 规则 |
|---|---|
| 权威来源 | `director_books`、`director_versions` 和完整 3F 重放。投影只用于 `shot` 加速。 |
| 命中条件 | 同一读书快照中，当前导演本的 `book_id`、`head`、`rules_version` 与读取的 `shot_id` 都匹配，且项目仍关联且输入版本相同。 |
| 命中校验 | 读取后再验证 `ShotView` 的项目、修订号、版本头与镜号；不一致就回退。 |
| 缺失或损坏 | 回退到完整导演本读取与 3F 重放，返回当前正确视图；损坏投影由 `verify` 报告。 |
| 查询写入 | `shot` 不写数据库。构建、重建或清除必须由调用者显式执行。 |
| 版本失效 | `commit_revision` 在同一事务内删除该导演本的全部投影；旧版本行即使被手动保留也不会匹配新 `head`。 |
| 恢复新实例 | 投影是纯派生的单镜数据，备份/恢复可以携带；工作区实例、审批与操作编号的隔离仍按 5B.2 规则。 |

`verify()` 除原有完整性、外键、项目与导演历史重放外，还核对每条投影的 JSON、项目、规则版本、版本头、修订号和镜号。损坏投影不阻止 `shot` 回退，但会使 `verify` 失败，需重建（`--force` 或先清除）。

## 2. 构建、检查与清除

投影不自动后台运行；维护是显式的，可由脚本、宿主或运维步骤按需调用。

```bash
jiang workspace workbench index --project-id <项目ID> --book-id <导演本ID> output/studio/workspace.sqlite
jiang workspace workbench index --force --project-id <项目ID> --book-id <导演本ID> output/studio/workspace.sqlite
jiang workspace workbench index --clear --project-id <项目ID> --book-id <导演本ID> output/studio/workspace.sqlite
jiang workspace info output/studio/workspace.sqlite
```

- 第一次 `index` 从当前导演本生成全部镜头；若当前版本、规则版本、镜数和连续镜号已完整匹配，且没有旧行，则返回 `built: false`，不重复写入。
- `--force` 即使标记为完整也重建，用于修复被外部改写或损坏的投影。
- `--clear` 删除该导演本的全部投影；之后 `shot` 自动回退到完整重放。
- `workspace info` 打印 `单镜投影` 条数和 `数据文件` 字节数（含存在的 `-wal` 伴随文件），供观察体积变化。
- 两个参数同时使用会被拒绝。

Python 入口：

```python
from pathlib import Path
from jiang_theatre.storage import WorkspaceStore
from jiang_theatre.workbench.sqlite import SqliteWorkbench

store = WorkspaceStore(Path("output/studio/workspace.sqlite"))
service = SqliteWorkbench(store, project_id, book_id)
report = service.build_index()  # built=False 表示已有完整投影
status = service.index_status()  # current_shots / stale_shots / 字节数
service.clear_index()  # 删除该导演本的全部投影
view = service.shot(6)  # 有投影时命中，否则回退到完整校验
```

`WorkspaceStore` 还提供低层 `load_projection`、`projection_status`、`replace_projections` 和 `clear_projections`；写入接口会验证项目、当前版本头、规则版本、连续镜号及 `ShotView` 内容，失败回滚。

`build_index` 返回 `ShotIndexReport`，字段包括 `project_id`、`book_id`、`head`、`revision`、`projection_version`、`shot_count`、`payload_bytes` 和 `built`；`index_status` 返回当前/过期镜数和字节数，便于宿主记录文件体积与延迟。

## 3. 迁移、备份和恢复

- **v1 / v2 → v3**：先运行 `jiang workspace migrate <数据库>`；程序在写锁内生成并核验旧结构备份，再在同一事务中执行结构升级。0.6.1 的备份名为 `.v1.backup.sqlite`，0.6.2 的备份名为 `.v2.backup.sqlite`。
- 已有 v3 数据库：`migrate` 只报告“已是最新版本”，不写文件。
- `restore` 可以从 v1、v2 或 v3 备份恢复；旧备份会升级到当前结构，并生成新的工作区实例。旧操作编号仍按 5B.2 规则不继承。
- 备份携带已构建的投影，因为它们可重建但不是数据库损坏的来源；不携带外部媒体。
- 旧程序打不开 v3 数据库，属预期保护。

## 4. 实际测量

2026-12-30，Windows、Python 3.13.14、SQLite 3.53.1，工作区日志模式 `delete`。使用公开样本《最后一封信》及重复集构造更大计划；每种情况先预热一次，再取 25 次 `SqliteWorkbench.shot` 的毫秒耗时。`before` 是完整读取与重放导演本，`after` 是当前版本有效投影命中；不含预览、确认、HTTP、鉴权或投影构建。数据库大小含项目输入、导演基线与历史；`payload` 是全部投影 JSON 的未压缩字节数。结果只表示该机器本次测量，不是服务等级承诺。

| 工作区 | 镜头 | 导演版本 | 查询前 P50 / P95 ms | 查询后 P50 / P95 ms | 构建 ms | 投影 payload 字节 | 含投影数据库字节 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 样本 V1 | 18 | 1 | 15.348 / 16.414 | 0.784 / 1.077 | 25.123 | 22,383 | 184,320 |
| 样本 V2（C6 听者修订后） | 18 | 2 | 19.063 / 19.842 | 0.815 / 0.916 | 24.469 | 22,430 | 249,856 |
| 交替维护后的历史版本 | 18 | 32 | 28.029 / 30.680 | 0.795 / 0.835 | 33.169 | 22,400 | 233,472 |
| 12 集样本 | 216 | 1 | 139.464 / 160.428 | 1.099 / 1.408 | 162.844 | 273,674 | 1,294,336 |
| 56 集样本 | 1,008 | 1 | 679.736 / 700.443 | 2.786 / 3.389 | 771.102 | 1,290,391 | 5,844,992 |

观察：

- 投影把单镜读取从整本历史重放中分离出来；历史越长，收益越明显（V32 查询前约 28 ms，查询后约 0.8 ms）。
- 1,008 镜时首次构建约需 0.77 秒、投影 payload 约 1.29 MB、数据库约 5.84 MB。是否启用投影是体积和读取延迟之间的选择；不构建也能正确查询。
- 提交新修订会清除该导演本投影；如果需要立即恢复热查询，宿主在提交后调用 `build_index`（或用户执行 `workspace workbench index`）。查询命中仍包含数据库打开、读取与 JSON 校验，并非零成本。
- 该结果没有覆盖断电、网络共享盘、并发写锁竞争或所有项目；后续阶段继续以真实负载观察。

投影只加速 `shot`。同一 1,008 镜样本的单独测量中，一次完整预览约 709 ms，一次确认提交（包含预览复核、确认回调、提交和回读）约 2,736 ms；`build_index` 约 0.77–0.81 秒，`clear_index` 约 10.5 ms。预览、确认、提交和业务重放仍每次核对完整导演本，**本版不承诺写事务持锁的 P95 目标**，也没有把投影当作提交依据。

## 5. 验收与未完成范围

验收测试见 [test_workbench_sqlite_index.py](../tests/test_workbench_sqlite_index.py)，覆盖默认不写投影、构建与幂等构建、命中路径不重放整本、提交后旧投影不冒充当前版本、损坏或错误版本回退、`--force` 修复、清除后回退、备份恢复、v2 → v3 迁移、迁移失败回滚、损坏投影的 `verify` 拒绝和 CLI 行为。相关 5B.1/5B.2 测试保持通过。

5B.4 的离线任务、任务取消/恢复和媒体清单在 0.6.4 交付；0.7.0 的本地回环 API 和 0.8.0 的只读 MCP 工具另行提供。仍未实现：后台常驻维护进程、全文检索、界面及后续 Agent Bridge/外部生成阶段。**4F 导演方案整合仍未完成**，本版未改变各层版本核对的独立要求。

[SQLite 工作区](DATABASE.md) · [SQLite 事务提交](SQLITE_WORKBENCH.md) · [持久化设计](PERSISTENCE.md) · [迁移说明](MIGRATION.md)
