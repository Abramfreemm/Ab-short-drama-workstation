# 匠之剧场：Python 五部分重写计划与第一部分总结

**验收日期：2026-12-25 · 本次范围：第 1 部分「本地项目管理与存储」**

> 后续进度：第二部分已完成[解析纠错和资产候选索引](ASSET_INDEX.md)、[多格式导入与来源追溯](MULTIFORMAT_IMPORT.md)、[身份确认与跨集连续性](CONTINUITY.md)及[资产包与修订](ASSET_PACK.md)；第三部分已完成 [A：剧情节拍与叙事单元](BEATS.md)、[B：语速与逐集排时](TIMING.md)、[C：摄影决策](CAMERA.md)、[D：平面调度与轴线检查](BLOCKING.md)、[E：多镜头分组与素材预检](PRODUCTION.md)及 [F：局部修订、锁镜与历史恢复](DIRECTOR.md)。第四部分已完成 [A：场景光影与环境照明](ILLUMINATION.md)、[B：剧情情绪与动态影调](GRADING.md)、[C：人物表演与接戏](ACTING.md)、[D：对白与声音导演](SOUND.md)和 [E：视觉风格与导演表达](STYLE.md)。第五部分已完成 [A：统一业务服务](SERVICE.md)、[B.1：本地 SQLite 工作区](DATABASE.md)、[B.2：SQLite 事务提交](SQLITE_WORKBENCH.md)、[B.3：SQLite 单镜投影](READ_VIEWS.md)、[B.4：SQLite 离线任务](OFFLINE_TASKS.md)、[C：本地回环 API](LOCAL_API.md)、[D：只读 MCP 工具](MCP.md)和 [E：Agent Bridge 首切片](AGENT_BRIDGE.md)。第四部分 F、Codex/WorkBuddy 真机联调与第五部分 F–K 仍待开发。本文其余部分保留第一部分验收时的范围与统计。

当前里程碑与后续交付标准以[正式路线图](ROADMAP.md)为准。本篇记录重写过程，旧版脚本名仅作历史对照，运行本仓库无需旧站或宿主应用。

## 一、完成了什么

同一份剧本现在可以在命令行中新建项目、保存参数、复制出另一版、关掉终端后重新打开，也可以导出备份并在新位置恢复。生成结果时，程序读取项目里保存的剧本和参数，调用已有 Python 引擎，不读取浏览器中的旧分镜。

本次在已有的「匠之剧场」Python 工程上继续开发，未改动用于对照的 JavaScript 工程。动工前，Python 已有文本解析、节奏、分镜、光影和结果导出，缺少一套把这些能力按项目组织起来的持久化机制。**因此先做项目库，再依次补齐后续业务能力。** 本文区分已有功能和本次新增，不代表五部分已全部迁移。

## 二、五部分架构与实施顺序

旧版以普通脚本共享全局变量。下表按职责拆分，而非把 31 个文件平均分组。同一文件中混合的职责分开归属，例如 `04-storage.js` 的项目读写属于第 1 部分，自定义分集规则属于第 2 部分。

| 顺序 | 职责与旧版对应模块 | Python 交接数据与验收条件 | 本轮状态 |
|---|---|---|---|
| **1. 本地项目管理与存储** | `01` 身份与时间、`04` 状态、`28` 项目管理、`29–31` 参数保存、备份和启动恢复 | `ProjectStore` 读写 `ProjectLibrary`，只把剧本和 `EngineOptions` 交给引擎。关掉进程能恢复当前项目，错误写入不破坏旧库。 | **已完成本文界定的本地范围** |
| **2. 剧本导入、解析与资产** | `02–08` 分类词库、示例、分集规则、中英解析、资产提炼；`19` 文件解码、`28` 手动资产 | 统一文本和来源映射 → `ParseResult` → 人物、场景、物品。以样本逐条核对集场、台词、人物与原始行号。 | 已有纯文本解析；后续补格式、规则和资产 |
| **3. 节奏与分镜编排** | `09–12` 台词、节奏、镜头语法、图位；`14–15` 时长拟合与分镜重排 | 解析结果和参数 → 按集分段与镜头时间码。台词不丢、时间码连续、来源完整、相同输入可复现。 | 已有基础引擎；本轮未改 |
| **4. 光影、表演与导演表达** | `02` 影调、`13–14` 光影和表演、`26–27` 导演阐述与标注 | 上一部分的段落、剧情信号 → 光影、表演、导演说明。可选标注失败时保留规则结果，不改变原台词。 | 已有基础光影；本轮未改 |
| **5. 输出与外部接入** | `16–18` 提示词、文档与网关，`20–25` 交互与服务，`27–31` 其余外部操作 | 消费公开契约，独立实现文档、界面和可选模型适配。离线核心不依赖外部服务；不照搬旧账号和浏览器权限实现。 | 已有 CLI 和结果 JSON；其余后续处理 |

实施顺序不等于强制运行顺序。例如当前引擎在分镜总装时已经调用基础光影模块；第 4 部分会扩展它，而不是再生成一套镜头。

## 三、先跑一个完整例子

以下命令在 **「匠之剧场」根目录**使用 PowerShell 运行。已有本地虚拟环境无需重新安装。新环境要求 Python 3.11+，安装步骤见 [README](../README.md#快速开始)。命令用独立目录，重复执行不会覆盖上次的结果。

```powershell
$py = '.\.venv\Scripts\python.exe'
$run = 'output/demo-' + [guid]::NewGuid().ToString('N')
$lib = "$run/library.json"

# 创建项目并保存剧本；单纯改备注或置顶，不会修改剧本或重置参数。
& $py -m jiang_theatre project --library $lib new '雨夜回廊' --script tests/fixtures/rain_night.txt
& $py -m jiang_theatre project --library $lib edit --pin --notes '首轮校对'
& $py -m jiang_theatre project --library $lib list

# 导出后恢复到一个新库，再从恢复的项目生成结果。
& $py -m jiang_theatre project --library $lib export -o "$run/backup.json"
& $py -m jiang_theatre project --library "$run/restored.json" import "$run/backup.json"
& $py -m jiang_theatre project --library "$run/restored.json" build -o "$run/from-project.json"
& $py -m jiang_theatre validate "$run/from-project.json"

# 与不经过项目库的原有命令对比。最后一行预期输出 True。
& $py -m jiang_theatre build tests/fixtures/rain_night.txt -o "$run/direct.json"
(Get-FileHash "$run/from-project.json").Hash -eq (Get-FileHash "$run/direct.json").Hash
```

样例结果：**2 集、3 场、5 段、26 镜**。`project build` 只生成本地解析与分镜 JSON，不生成视频，不发起模型请求。

### 命令速查

下表省略前缀 `python -m jiang_theatre project --library <库路径>`。执行 `list` 可获得完整项目 ID，`*` 标记当前项目。

| 子命令 | 行为 |
|---|---|
| `new 标题 [--script 文件]` | 创建并切换。目标库不存在时创建，不自动写入演示剧本。空项目可保存，不能生成结果。 |
| `list [--query 关键词] [--sort updated/created/name]` | 搜索标题、备注，忽略字母大小写。置顶优先，再按修改时间、创建时间倒序或名称升序排列。名称按 Unicode 排序，不是拼音排序。 |
| `edit [--id ID] [--title 标题] [--notes 备注] [--pin 或 --no-pin] [--script 文件]` | 只修改给出的字段。仅置顶不改变内容修改时间。 |
| `switch ID` | 切换当前项目，未知 ID 不写入。 |
| `copy [--id ID]` | 新 ID，标题追加“ · 副本”，取消置顶，保持原当前项目。 |
| `delete ID` | 立即删除指定项目，至少保留一个。删除当前项目后选择存储顺序中的首项，建议先导出备份。 |
| `export -o 文件 [--id ID]` | 默认导出整个项目库；指定 ID 时只导出该项目。不会覆盖已有文件。 |
| `import 备份文件` | 从原生或旧版备份恢复；已有库只追加、不会整库替换。 |
| `build -o 文件 [--id ID]` | 使用所选项目的最新剧本和参数重新计算，不覆盖已有输出，不更改当前项目。 |

`new` 和 `edit` 支持 `--aspect`、`--pace-mode`、`--segment-seconds`、`--episode-target-seconds`、`--max-dialogue-chars`、`--seed`、`--style`。时长单位是秒。`edit`、`copy` 和 `build` 省略 `--id` 时操作当前项目。`--style` 目前只保存标识，不代表旧版风格库已经移植。

### Python 接入

```python
from jiang_theatre import generate
from jiang_theatre.storage import ProjectStore

store = ProjectStore("output/my-projects.local.json")
created = store.create("站台", script="第1集\n外 站台 夜\n小林：末班车还没走。")
store.update(created.id, notes="预演", options={"aspect": "16:9", "segment_seconds": 20})
project = store.read().get()  # 不传 ID 读取当前项目
result = generate(project.script, project.options)
print(project.title, result.storyboard.total_shots)
```

## 四、实现与旧版迁移

| 旧版逻辑 | 新版实现 | 设计取舍 |
|---|---|---|
| `defaultProject`、`activeProject`、`touch` | [项目与项目库契约](../src/jiang_theatre/storage/models.py) | ID 唯一、时间带时区、当前指针必须有效。时间和 ID 不进入分镜结果。 |
| `loadAll`、`persist`、`newProject`、`switchProject`、`duplicateProject` | [本地仓储](../src/jiang_theatre/storage/store.py) | 一个路径一个库。修改前重读，列表与当前 ID 同次提交；读到坏文件不以空库替代。 |
| `exportProject`、`exportAll`、`importAll` | [浏览器备份转换](../src/jiang_theatre/storage/legacy.py) 与 [项目库 Schema](../schemas/project-library.schema.json) | 旧格式只提取允许字段；新版备份直接使用项目库格式。 |
| `healParse`、参数回填与触发生成 | [命令行入口](../src/jiang_theatre/cli.py) → [原有生成流程](../src/jiang_theatre/pipeline.py) | 不持久化派生缓存。只在显式 `build` 时计算，避免打开旧库就改写手工成果。 |
| 浏览器存储、文件下载 | [本地文件与 JSON 边界](../src/jiang_theatre/security.py) | 限制大小与嵌套结构，检查重复键和敏感字段；先写临时文件，再发布。 |

### 备份导入规则

- **新版项目库**：`kind=jiang-theatre-projects`、`schema_version=1.0`。恢复到新路径时保留 ID、时间和当前项目。追加到现有库时生成新 ID，原项目不变，切换到备份对应的当前项目。重复追加会增加副本。
- **旧版单项目**：`kind=ai-drama-project`、`v=2`。**旧版整库**：`__type=aidrama-studio`、`version=1`。迁移时重新生成 ID 和时间；整库依据旧 `activeId` 映射当前项目，失效时选导入列表首项。空标题补为“未命名项目”。
- **迁移字段**：`title`、`script`、`notes`、`pinned`；`styleId → style`、`opts.aspect → aspect`、`shotDur → segment_seconds`、`epTarget → episode_target_seconds`、`paceMode → pace_mode`。旧别名 `fast/normal/slow` 分别映射到 `vertical/standard/horizontal`。剧本去除开头 BOM，换行统一为 LF。
- **请保留旧版原备份。** 当前不迁移网关配置、浏览器账号、解析缓存、手改分镜、资产及手动补充项、图片、视频任务、逐集时长、方言和地区覆盖等。不会读取浏览器数据目录，须由用户从旧版导出 JSON。发现禁止的敏感字段、缺少剧本、未知版本或参数不合法时整批失败，不写入部分项目。
- **两类 JSON 不可混用**：`project export` 产物可用 `project import` 恢复；`project build` 产物是 `jiang-theatre-result`，用 `validate` 校验，不是备份。

可用[旧版单项目样本](../tests/fixtures/legacy_project_v2.json)试迁移，不必接触私人剧本：

```powershell
& $py -m jiang_theatre project --library "$run/migrated.json" import tests/fixtures/legacy_project_v2.json
& $py -m jiang_theatre project --library "$run/migrated.json" list
```

### 存储边界

项目库是本地明文 JSON，包含原文和备注。使用受控目录保存，勿提交到公共仓库。单剧本上限 2 MiB、50,000 行，整个库或备份上限 32 MiB；建议按作品分库。不是多人授权或加密存储。

写入采用同目录独占锁；并发写入会报错而不是排队。进程异常退出后如果遗留 `.<库文件名>.lock`，先确认没有其他写入进程并备份项目库，再处理残留锁。请勿让其他程序同时改写同一文件。已有文件更新使用原子替换；新建输出在 Windows 上用不覆盖的重命名，POSIX 上要求文件系统支持硬链接。

## 五、验收记录与下个交接点

本机环境：Windows、Python 3.13.14、Pydantic 2.14.4。未对其他系统作运行承诺。

| 检查项 | 实测结果 |
|---|---|
| 改写前后回归 | 原 25 项 + 新增 28 项，**53 项全部通过**；全工程语句覆盖率 96%，新增 `storage` 包语句覆盖率 100%。覆盖率不是全场景兼容证明。 |
| 旧版交叉核对 | 用 Node.js 26.15.1 执行工作区旧版的 `defaultProject`、`duplicateProject`、`exportProject`、`exportAll`，以本地文件替代浏览器下载。单项目导入后复制得到 2 行、整库导入得到 3 行；逐行核对标题、备注、剧本、置顶、风格、画幅、分段时长、每集目标、有效节奏、当前项目标志，均匹配。此项为一次性对照，不依赖线上服务。 |
| 端到端 | [雨夜样本](../tests/fixtures/rain_night.txt)经过独立进程创建、备份、恢复、生成和校验，与同参数直跑的 JSON 逐字节一致。 |
| 异常处理 | 覆盖重复 ID、失效引用、坏 JSON、错误参数、并发锁、发布前出现同名文件、写入中断、容量超限和最后一个项目保护。 |
| 工程检查 | Ruff 静态检查与格式检查、mypy 严格类型检查、Bandit 均通过。原 4 份结果 Schema 未改，新增 1 份项目库 Schema。 |

回归入口：[仓储及迁移测试](../tests/test_project_store.py) · [命令行测试](../tests/test_project_cli.py) · [Schema 一致性测试](../tests/test_cli.py)。复查命令：

```powershell
& $py -m pytest --cov=jiang_theatre --cov-report=term-missing
& $py -m ruff check .
& $py -m ruff format --check .
& $py -m mypy
& $py -m bandit -c pyproject.toml -r src
```

**第二部分的起点**：以 `Project.script` 为原文、现有 `ParseResult` 为基线，先固定中文集场编号、英文场景标题和混排的最小样本，再扩展文件解码与资产提炼。新增字段时需同步提供契约、迁移说明和回归测试。本轮没有实施第 2～5 部分的业务改写。
