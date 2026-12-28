# 第五部分 B.1 · 本地 SQLite 工作区

**匠之剧场 0.6.1 · 2026-12-28**　[快速安装](../README.md#快速开始) · [路线图](ROADMAP.md) · [持久化设计](PERSISTENCE.md) · [5A 统一业务服务](SERVICE.md) · [安全约定](../SECURITY.md)

0.6.1 交付 **5B.1：SQLite 工作区基础与无损迁移**。它把已有的项目库和 3F 导演本显式导入一个本地数据库，能原样导出，能备份到单文件并恢复为新工作区。原项目库、原导演本和其他 JSON 文件不被移动或覆盖。

本版是本地存储基础，不是新的业务提交入口：`workbench` 仍按 5A 直接使用 JSON 导演本；数据库版预览、确认、条件提交和幂等回执属于 **5B.2**。没有启动 HTTP 服务、MCP、图形窗口、模型调用或付费生成，也不迁移媒体、生产任务或旧版缓存。4F 导演方案整合仍待开发。

## 1. 建立一个工作区并导入已有项目

需要 Python 3.11+，实际 SQLite 运行库至少 3.37。0.6.1 的本机验证使用 Python 3.13.14、SQLite 3.53.1；WAL 默认使用门槛为 SQLite 3.51.3，较低但受支持的运行库自动使用单文件兼容模式 DELETE，数据契约不变。以下示例使用公开样本，请从未使用的输出目录开始。

```bash
jiang project --library output/studio/library.json new "最后一封信" --script tests/fixtures/acting.md
jiang project --library output/studio/library.json list
jiang production plan tests/fixtures/acting.md --strict -o output/studio/letter-plan.json
jiang workbench init output/studio/letter-plan.json --root output/studio --project letter
jiang workspace create output/studio/workspace.sqlite
jiang workspace import output/studio/workspace.sqlite output/studio/library.json
```

`create` 拒绝覆盖已有数据库，也拒绝残留的 `-wal`、`-shm` 或 `-journal` 伴随文件。`import` 只接受原生项目库 JSON 或仍受支持的旧版浏览器备份；只导入用途明确的剧本、标题、备注、置顶、参数和来源映射，不导入旧缓存、在线任务、资产或凭证。原备份请保留。

`list` 会显示完整项目 ID。将该 ID 填入下面命令的 `--project`，把 3F 导演本导入同一工作区：

```bash
jiang workspace import-book output/studio/workspace.sqlite output/studio/letter.director.json --project <完整项目ID>
```

提供 `--project` 时，工作区会核对导演本原稿摘要、行数、引擎参数和来源映射，再用原生产计划规则重放原稿；无法证明同源的导入被拒绝。省略 `--project` 时导演本可以保留为未关联记录，不能冒充某个项目的版本。同一项目与基线的导演本只允许导入一次，不覆盖或自动合并另一条历史分支。

## 2. 查询、导出和核验

```bash
jiang workspace info output/studio/workspace.sqlite
jiang workspace list output/studio/workspace.sqlite
jiang workspace books output/studio/workspace.sqlite
jiang workspace verify output/studio/workspace.sqlite
jiang workspace export output/studio/workspace.sqlite --id <完整项目ID> -o output/studio/project.json
jiang workspace export-book output/studio/workspace.sqlite --book <完整导演本ID> -o output/studio/director.json
```

导出的项目使用既有 [ProjectLibrary](../schemas/project-library.schema.json)，导演本使用既有 [DirectorBook](../schemas/director-book.schema.json)。导出重新从数据库读取并重建对象，再由原 Pydantic 契约与导演历史重放校验；不会回写原 JSON，也不会修改数据库。

`verify` 先运行 SQLite 的完整性与外键检查，再逐项检查项目输入摘要、当前项目指针、导演版本链和同源关系。数据库通过页完整性检查不代表业务内容正确：即使一条修订仍是合法 JSON，替换其中的历史理由也会被重放拒绝。

## 3. 备份、恢复与运行模式

```bash
jiang workspace backup output/studio/workspace.sqlite -o output/studio/backup.sqlite
jiang workspace restore output/studio/backup.sqlite -o output/studio/restored.sqlite
jiang workspace info output/studio/restored.sqlite
```

`backup` 在核验后用 SQLite Backup API 生成一致的快照，并转为单文件兼容模式；目标已存在时拒绝，不提供覆盖开关。备份包含项目输入、项目元数据、导演基线和修订；**不包含**外部图片、视频、音频或旧项目库中的无关字段。

`restore` 先核验备份，再在目标位置原子发布一个新工作区，并生成新的工作区实例 ID。恢复到已存在路径会拒绝，旧库和备份本身都保持不变；归档后请同时保留你自己的备份校验记录。后续审批机制会按实例 ID 隔离，因此换目录、复制文件或恢复副本都不会让旧批准自动生效。

`create --journal-mode` 提供三种选择：

| 模式 | 行为 |
|---|---|
| `auto` | 默认。SQLite 3.51.3 或以上使用 WAL + `FULL`，否则使用 DELETE + `EXTRA`。 |
| `wal` | 要求 SQLite 3.51.3 或以上，用于先分离读取与写入。低版本明确拒绝。 |
| `delete` | 使用 DELETE + `EXTRA`，便于兼容或单文件归档。 |

每个读取或写入操作都重新打开连接并读回 `foreign_keys=ON`、`trusted_schema=OFF`、日志模式和同步级别。已有 WAL 工作区在较旧运行库上会被拒绝打开，不会自行切换日志模式。忙碌等待有限，不无限挂起。

## 4. Python 入口

从显式模块导入，不使用任何环境变量或默认目录：

```python
from pathlib import Path
from jiang_theatre.storage import WorkspaceStore

store = WorkspaceStore(Path("output/studio/workspace.sqlite"))
print(store.info())
library = store.export_library()
book = store.book(store.books()[0].book_id)
```

| 方法 | 作用 |
|---|---|
| `WorkspaceStore.create(path, journal_mode="auto")` | 新建空工作区；已有文件或伴随文件时拒绝。 |
| `WorkspaceStore(path)` | 打开并核对应用标识、结构版本、迁移摘要和日志模式。 |
| `import_library(library)` | 只向空工作区导入 `ProjectLibrary`，事务内原子提交。 |
| `add_book(book, project_id=None)` | 导入 3F `DirectorBook`；给定项目时强制同源核对。 |
| `projects()` / `export_library(...)` / `books(...)` / `book(...)` | 只读查询与 JSON 等价对象重建。 |
| `verify()` | 数据库与领域内容的完整核验。 |
| `backup(destination)` / `WorkspaceStore.restore(backup, destination)` | 单文件一致备份与恢复为新实例。 |

## 5. 当前数据边界和限制

数据库结构版本为 `application_id` 标识的 `1`，包含 `project_inputs`、`projects`、`workspace`、`director_books`、`director_versions` 和 `schema_migrations`。项目输入和导演版本不由应用改写或删除，数据库层用触发器阻止直接改写/删除；`director_books` 的当前指针通过延迟外键与真实版本链关联。未知更高结构版本、迁移摘要不符或非本程序格式均拒绝写入。

- 每个数据库文件由本机单用户使用。不要把活动数据库或伴随文件放进网络共享盘、同步盘或其他程序会替换的目录。
- SQLite 文件默认不加密；`SECURITY.md` 中的本地文件权限约定同样适用于它。备份也不加密。
- 这一版尚未接受项目编辑、新的导演修订、任务或媒体登记；这些由 5B.2–4 分别实现。工作台项目代号与这里的完整项目 ID 尚未绑定。
- 不改变原 JSON 工作流，不建立 JSON 与 SQLite 的双主同步。导出的文件只是副本；再次导入须使用新工作区或等后续显式合并能力。
- 旧浏览器备份转换只保留第一部分已支持的字段，不会把旧界面缓存或平台凭证当作本地事实。

## 6. 验收记录

本版新增 `WorkspaceStore`、`workspace` 命令行、独立测试和干净构建校验；`tools/check_dist.py` 增加本指南到源码包清单。新增测试覆盖：空库创建和路径拒绝、两种日志模式与低版本保护、原生库/旧浏览器备份/来源映射无损往返、导演修订链重放和同源拒绝、失败回滚、触发器保护、页完整但历史被改写的语义拒绝、单文件备份恢复与新实例、并发创建和损坏文件错误映射。具体数量见本次提交说明与 CI 结果。

[公开契约](CONTRACTS.md) · [应用测试](../tests/test_workspace_store.py) · [命令行测试](../tests/test_workspace_cli.py) · [迁移说明](MIGRATION.md)
