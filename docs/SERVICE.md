# 第五部分 A · 统一业务服务

**匠之剧场 0.6.0 · 2026-12-28**　[快速安装](../README.md#快速开始) · [工作台路线](ROADMAP.md) · [导演本](DIRECTOR.md) · [安全约定](../SECURITY.md)

《最后一封信》中，程舟说“其实我早就认出了你的字。”如果想先看林晓听到这句话时的反应，不仅要把 C6 改成听者镜，还要检查同组里后面三个镜头的图号。5A 将**查看当前单镜、核对变更、确认、提交**收进同一个本地 Python 服务。命令行调用同一实现，不复制构图、时钟或锁镜规则。

本版面向本机单用户。不会连接外部模型、接管旧项目库或生成媒体。它直接使用 3E 生产计划和 3F 导演本，不要求先做 4F。第四部分的整合、桌面窗口和外部 Agent 接入均不在本版范围内。0.6.2 起，同一套预览与回执规则也通过 [SqliteWorkbench](SQLITE_WORKBENCH.md) 在本地 SQLite 工作区条件提交；0.6.3 的[单镜投影](READ_VIEWS.md)只是可重建的读取优化，缺失或损坏时回退到完整权威视图；0.6.4 的[离线任务](OFFLINE_TASKS.md)只执行本地媒体清单校验，不访问外部网络或模型；0.7.0 的[本地回环 API](LOCAL_API.md)只绑定本机回环并复用这些用例；0.8.0 的[只读 MCP 工具](MCP.md)只通过 stdio 暴露读取和预览；0.9.0 的 [Agent Bridge](AGENT_BRIDGE.md)只做受控 MCP stdio 发现/只读调用；0.10.0 的 [独立工作台](WORKBENCH_UI.md)以同一预览/确认流程提供原生回环网页；5A 文件模式的命令和行为保持不变。

## 1. 看一镜，预览一次真实变化

先[安装](../README.md#快速开始)，在完整仓库或同版源码解压目录执行。以下步骤从一个全新的 `output/desk` 目录开始，第一次命令创建它；若目录中已有同名文件请换一组新路径。命令行输入与输出采用 UTF-8。

```bash
jiang production plan tests/fixtures/acting.md --strict -o output/desk/original.json
jiang workbench init output/desk/original.json --root output/desk --project letter
jiang workbench shot --root output/desk --project letter --shot 6
jiang director sheet output/desk/letter.director.json --shot 6 --subject listener --name 林晓 --angle 侧面 --reason "先看林晓的反应" -o output/desk/first.json
jiang workbench preview --root output/desk --project letter --sheet output/desk/first.json --markdown -o output/desk/review.json
```

`init` 在已存在的本机目录创建 `letter.director.json`，不覆盖已有文件。3E 输入从 V1 开始；3F 输入保留整个修订链、当前版本、媒体清单和锁。不移动原件，也不把原件路径写回项目。媒体清单中的相对路径仍相对原来的媒体根，工作台不读取这些文件。

`shot` 只返回所选摄影镜的原文片、时码、声画关系、图位、音位和版本。片段仍指向 3F 当前导演本的原始 F 号。不会把同一行后半段的对白、全组原文、其他镜的资产、外部媒体路径或旧修订理由混进查询。

`director sheet` 复用[原修订表](../schemas/director-edits.schema.json)，带上父版序号和完整摘要。`preview` 在内存中重算；不带 `-o` 时不创建任何文件。`--markdown` 只改变终端展示；`-o` 写入的始终是可复核 JSON，不能用已有文件、导演本或锁文件名。预览不是批准，不能当作新导演本。

### 预览应该看到什么

| 摄影镜 | 变更前 | 变更后 | 影响原因 |
|---|---|---|---|
| C6 | 程舟，近景、平视、同期 | 林晓，近景、侧面、画外续声 | 保留程舟发言及原文，改取听者反应。 |
| C7 | 林晓，图 3 | 林晓，图 2 | 构图不变，人物参考重新编号。 |
| C8、C9 | 程舟，图 2 | 程舟，图 3 | 构图不变，人物参考重新编号。 |

本例的 C6 仍在 **7,626–10,613 ms**，全剧仍是 **31.799 秒**。G2 更新交接，G3 只建议核对接戏。C7–C9 没有被重新设计，但如果 C8 已锁，修改 C6 也会间接触锁，服务拒绝接受整笔变更。换成只将 C6 压到 2,500 ms 的提案时，总长变为 31.312 秒，C7–C18 的绝对时码前移 487 ms，G3、G4 只改时间表。

## 2. 确认提交或取消

```bash
jiang workbench apply --root output/desk --project letter --preview output/desk/review.json
```

在本机交互终端核对**重新生成的差异**。确实要写入时，按终端给出的 `APPLY 项目代号 本次预览摘要前12位` 逐字输入并回车。没有通用确认码、`--yes`、批准文件或环境变量。直接回车、输错、EOF、中断或从管道读入都不会采用。标准输入与显示确认信息的标准错误流都需要连接交互终端；成功回执从标准输出返回。

采用后，工作台将新版本追加到原导演本的 `history`，**原子替换该工作副本**。不是覆盖原始生产计划，也不另建一份需要手动选择的“最新版本”。本次回执中的 `previous_head` 是原版摘要，`head` 是新导演本的版本摘要，与预览中的 `record.head` 相等。确认后可关掉窗口，再运行：

```bash
jiang workbench shot --root output/desk --project letter --shot 6
jiang director history output/desk/letter.director.json
jiang director check output/desk/letter.director.json --base output/desk/original.json --strict
jiang style plan --parent output/desk/letter.director.json --preset ink --strict -o output/desk/current-style.json
```

第一条应显示 V2，画面主体林晓，声音仍来自程舟。最后一条基于当前导演本按默认参数重新建立后续计划，**不是迁移此前的人工照明、影调或其他下游修订**；旧版派生文件保留，不自动改写。上传和计费不在该操作中。

## 3. 验证过期拒绝与恢复

刚才的 V1 审阅稿已经过期。再次使用它应返回 **2**，不会弹出确认，也不会新增 V3。若第一次选择取消，项目仍在 V1，此时预览并未因取消而过期，但重新使用仍需一次新的确认。

```bash
jiang workbench apply --root output/desk --project letter --preview output/desk/review.json
```

恢复也是一次独立修订。下面的命令只在已经成功提交 V2 后执行：

```bash
jiang director sheet output/desk/letter.director.json --restore 1 --reason "恢复原来的发言镜" -o output/desk/undo.json
jiang workbench preview --root output/desk --project letter --sheet output/desk/undo.json --markdown -o output/desk/undo-review.json
jiang workbench apply --root output/desk --project letter --preview output/desk/undo-review.json
jiang director diff output/desk/letter.director.json --from 1 --to 3 -o output/desk/check-restore.md
```

第二次确认得到 V3。C6 和各组回到原设计，V2 仍可复核。恢复始终遵守**当前的锁**，恢复内容相同、恢复未来版本或触锁时不会静默生成新版本。

## 4. 给 Python 调用者的入口

下面在执行完第一节、还未采用的 V1 上运行。这里没有配置批准回调，因此可以查看或预演，不能直接采用。CLI 与 Python 在同一工作区、同一项目、相同版本和相同请求下都应得到完全相同的预览对象。

```python
from pathlib import Path
from jiang_theatre import DirectorSheet, ShotEdit, Subject
from jiang_theatre.workbench import Workbench, review_markdown

service = Workbench(Path("output/desk"), "letter")
shot = service.shot(6)
request = DirectorSheet(
    expected_revision=shot.revision,
    expected_head=shot.head,
    reason="先看林晓的反应",
    shots=(ShotEdit(shot_id=6, angle="侧面", subject=Subject(kind="listener", name="林晓")),),
)
review = service.preview(request)
assert review.record.impact.changed_shots == (6, 7, 8, 9)
print(review_markdown(review))
```

受信程序可在构造工作台时注入 `confirm`，接收刚刚重新计算的只读 `ChangePreview`。应先展示影响，只有在用户明确同意该次变更后才返回完整的 `review_id`，否则返回 `None`。回调只由受信宿主提供，不能由提案数据指定。不要将 Python 执行权、终端控制权、任意文件操作或可注入回调的构造函数交给外部 Agent。

| 调用 | 权限与副作用 |
|---|---|
| `initialize(source)` | 为明确提供的 3E/3F 建一个新副本；同名文件拒绝覆盖。 |
| `shot(shot_id)` | 重新读取并校验生效导演本，只返回一镜。 |
| `preview(sheet)` | 内存里计算修改前后、锁、时间、交接、素材差异和阻断。 |
| `apply(preview)` | 校验范围与完整预览，确认后在写锁内复读并重放，成功才发布及返回回执。 |

## 5. 失败路径和范围

- **限制修改范围。** 每笔只允许一镜的构图、主体、景别、摄影运动或时长调整，或单独锁定一镜、解锁一镜、恢复一次。批量修订、手动坐标、媒体增删以及需要新文件核验的修改交给[原导演命令](DIRECTOR.md)。不将这类操作偷偷加入已批准的请求。
- **拒绝错误版本。** 先核对本地作用域、当前版本、变更表及重新生成的范围。预览被修改、错用项目或换目录时须重做。即使能重算摘要，也不能把另一份变更解释伪装成真实差异。摘要不是登录凭证或数字签名。
- **不在等待确认时占锁。** 两个窗口可以各自查看。等用户确认后用排他创建的锁串行写入，重读并检查现版、锁和完整 3F 记录，随后写同目录临时文件，同步数据并原子替换。两个窗口同时批准同一父版，最多一个能提交。忙时返回错误，不删除他人的锁、不自动重试。
- **恢复不确定结果。** 若程序中断、终端没有收到成功回执，先用 `shot`、`director history` 查看现版摘要，和 `record.head` 比较。若已提交不要重复提交。若父版未变且无其他写入者，重新核对后再试。崩溃可能留下 `.letter.director.json.lock`；备份工作副本并确认没有进程写入后，由文件所有者人工处理。原子替换不等于断电备份。
- **只用自有本机目录。** 项目代号为 1–48 位小写 ASCII 字母、数字、短横线或下划线，首位为字母或数字，不能使用设备名。工作区拒绝上行路径、链接和重解析点，导演本须为非硬链接的普通文件。不要在共享文件系统或其他程序能直接替换文件的目录使用。CLI 的原件、修订表和另存目标由本机操作者显式指定，不是远程路径沙箱。
- **检查结果不等于可开拍。** 正式提交要求整份导演本没有逻辑阻断，并非素材已到位。`preview` 能列出冲突时返回 2，显式指定的审阅稿可留作诊断。所有导出的单镜视图仍可能含台词；预览可能含姓名、卡号、用户理由和时码，请勿公开私人项目。

## 6. 验收记录

2026-12-28，Windows / Python 3.13.14：既有 1,888 项加本次 116 项，合计 2,004 项通过。工作台模块与命令行语句覆盖率 100%，全工程约 98%。用 0.5.4 正式安装包导出的生产计划核对单镜、图位与时间；额外启动两个独立进程连续做三轮同版竞争提交，各轮均只有一笔生效。自动测试使用隔离目录、测试确认回调或模拟终端；不将测试回执当成实际用户批准。

[公开契约](CONTRACTS.md) · [应用测试](../tests/test_workbench.py) · [终端测试](../tests/test_workbench_cli.py) · [变更与迁移](MIGRATION.md)
