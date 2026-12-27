# 第三部分 E：多镜头生产组与素材预检

**匠之剧场 0.4.5 · 2026-12-27**　[生产计划 1.0](../schemas/production-plan.schema.json) · [分组参数](../schemas/production-options.schema.json) · [媒体清单 1.0](../schemas/production-media.schema.json)

`production` 把已经定时、取景和调度的剧本整理成一次次**拟生成任务**。它回答的是：这一组包含哪些摄影镜？每片用哪张场景、人物、妆造和道具参考？谁真正说话？下一组从什么状态开始？还缺哪些媒体？

这是离线生产计划，不会调用模型、读取网络媒体、上传或创建视频。**卡片关联正确、清单中有记录、文件实测一致是三个不同的结论。** 仅拿到计划不能证明素材可用；文件核验也不能证明照片中的人物或录音中的声音正确。

## 从《还钥匙》看一次交接

使用[剧本](../tests/fixtures/blocking.md)与[示例身份确认表](../tests/fixtures/blocking.review.json)。这张表只适用于本例，明确指定三处钥匙为同一实物、两场林晓和程舟分别为同一人；不会将同名人物自动合并。上游有 17 个摄影镜、18 个原文片，总长 36.440 秒。

| 8 秒上限，保留原段 | 摄影镜 | 时长 | 参考图 / 参考音频 | 主要接戏信息 |
|---|---|---:|---:|---|
| G01 | C1–C3 | 6.744 秒 | 3 / 1 | 首片林晓在窗边，程舟尚未走入。值班员仅列在出场表，不占图位。 |
| G02 | C4–C6 | 7.816 秒 | 4 / 2 | 从双人关系切入过肩，场内二人位置仍可追溯。 |
| G03 | C7–C8 | 6.256 秒 | 5 / 1 | 程舟拿起钥匙并交给林晓，林晓随后说话。 |
| G04 | C9–C11 | 5.822 秒 | 5 / 1 | 开场时钥匙在林晓手里，收尾时在桌上。 |
| G05 | C12–C15 | 6.205 秒 | 4 / 2 | 林晓起身、离场。桌上钥匙保留为空间状态，不自动作为本组物件图。 |
| G06 | C16–C17 | 3.597 秒 | 2 / 2 | 新场从电话声切入。林晓有音号、没有人像图位，程舟有图也有音。 |

G03 的图片顺序是图 1 值班室、图 2 程舟、图 3 林晓、图 4 钥匙、图 5 开场站位；音 1 是林晓。图号和音号分别从 1 起，每组重排，不是全剧人物编号。

| 组内时间 | 原镜与行 | 逐片实际使用 | 声音 |
|---|---|---|---|
| 0.000–1.700 | C7 / T7 · 第 10 行 | 图 1、2、4、5：程舟拿起钥匙 | 无对白 |
| 1.700–3.400 | C7 / T7 · 第 11 行 | 图 1、2、3、4：程舟将钥匙递给林晓 | 无对白 |
| 3.400–6.256 | C8 / T8 · 第 12 行 | 图 1、3：切回林晓 | 音 1：“明天开门的人就不是我了。” |

前两片使用同一把钥匙，第三片没有钥匙图位，但交接状态不能丢。`G03.closing` 和 `G04.opening` 都是林晓持有钥匙。G04 的人物图顺序变为林晓在前，开场 SVG 用字母区分人物，并在右侧标出本组图号。原场结束后不把值班室的钥匙带到站台。

### 同场重组与反例

- 用 `--regroup --max-ms 15000` 允许突破旧分段、仍不跨场，得到 4 组：C1–C3 6.744 秒、C4–C8 14.072 秒、C9–C15 12.027 秒、C16–C17 3.597 秒。原文、镜序和总时长不变。
- 增加 `--min-ms 4000` 时，站台整场仅有 3.597 秒，G06 少 403 毫秒。不会从上一场借时、补对白或假装达标。
- 原分段下指定 `--max-images 4`，C7 单镜需要场景、两人、钥匙和组首站位共 5 个图位。程序隔离该镜，保留全部需求并阻断，而不是悄悄丢图。经人工判断可以取消站位图时，才显式用 `--no-layout` 重建。
- [《站台》](../tests/fixtures/continuity.md)保留原审定身份和卡片修订：林晚的造型由 `look.c1.1.v1` 变成 `look.c1.1.v2`，林总的参考声音仍对应 `character.c1.1`。手机完好版与摔碎版分别对应 `prop.p5.1.v1` 和 `prop.p5.1.v2`。两名轮班保安不共用身份。C5 只有对白提到手机，C6 换衣，不为二者加手机参考。

## 复现命令

按 [README](../README.md#快速开始) 在源码根目录安装，以下命令用于 PowerShell。只安装 Wheel 不含示例剧本。所有写出均创建新文件，默认不覆盖。

```powershell
$py = '.\.venv\Scripts\python.exe'
$run = 'output/production-' + [guid]::NewGuid().ToString('N')
$src = 'tests/fixtures/blocking.md'
& $py -m jiang_theatre timing plan $src --pace-mode standard --segment-seconds 8 --strict -o "$run/time.json"
& $py -m jiang_theatre camera plan --timing "$run/time.json" --strict -o "$run/camera.json"
& $py -m jiang_theatre blocking plan --camera "$run/camera.json" --source $src --strict -o "$run/original.json"
& $py -m jiang_theatre pack build $src --review tests/fixtures/blocking.review.json --strict -o "$run/cards.json"
& $py -m jiang_theatre production link "$run/original.json" --source $src --pack "$run/cards.json" -o "$run/linked.json"
& $py -m jiang_theatre production plan --blocking "$run/linked.json" --max-ms 8000 --require-audio --strict -o "$run/plan.json"
& $py -m jiang_theatre production check "$run/plan.json" --blocking "$run/linked.json" --source $src --pack "$run/cards.json" --strict
& $py -m jiang_theatre production report "$run/plan.json" -o "$run/report.md"
& $py -m jiang_theatre production trace "$run/plan.json" --group 3
& $py -m jiang_theatre production map "$run/plan.json" --group 4 -o "$run/g04.svg"
& $py -m jiang_theatre production export "$run/plan.json" --group 3 --strict -o "$run/g03.json"
& $py -m jiang_theatre production plan --blocking "$run/linked.json" --regroup --max-ms 15000 --require-audio --strict -o "$run/held.json"
```

已有带包的 [3D 调度](BLOCKING.md) 时，可直接从 `production plan --blocking` 开始。不带包的历史调度仍可预排，但会标注 `no_pack`。`production link` 需要匹配的原件与包，在新文件中重建 3A–3D，比较全部 C 镜和各集完整时钟，再以相同布局参数重算调度。别名核对后调度中的显示名、状态和问题可能变化。原 3A 已有包指纹时禁止换成另一个版本。如果需要新的身份决定，请从原稿另建资产分支，再重新核对上游。

从裸剧本或 `--library 库文件 [--id 项目ID]` 开始时，按默认或已存参数建立新计划；未传 `--pack` 会在内存中提取未审定的资产候选。它不等价于恢复一份已有的定制排时。`--id` 不切换当前项目。

## 如何准备真实媒体

1. 先读生产报告中的待补清单。同一卡号按类型去重。《还钥匙》启用必需音频时需要 **5 张图片和 2 条人物音频**：两处场景、两名人物、钥匙，以及林晓和程舟的参考声音。站位图由坐标派生，另列图号，不计入外部文件缺口。样例包不含真实人物图或录音。
2. 准备有权使用的本地素材。按 `<卡号>.png` 或 `<人物身份卡号>.wav` 命名，例如 `scene.s1.v1.png`、`character.c1.1.png`、`character.c1.1.wav`、`prop.p10.1.v1.png`。若指定妆造，需对应的 `look.*` 图片；不会用身份照顶替。目录扫描只读第一层，忽略无关文件；同卡多图、未知标准卡号、内容重复或错版拒绝。
3. 在上面同一次 PowerShell 会话执行下面命令。将目录变量改为实际存在的媒体目录。如果只有首版计划而未创建清单，先 `scan` 再另存一份带清单的计划。

```powershell
$refs = 'my-local-references'
& $py -m jiang_theatre production scan --pack "$run/cards.json" --media-root $refs -o "$run/media.json"
& $py -m jiang_theatre production plan --blocking "$run/linked.json" --max-ms 8000 --require-audio --manifest "$run/media.json" --media-root $refs --require-media -o "$run/checked.json"
& $py -m jiang_theatre production check "$run/checked.json" --manifest "$run/media.json" --media-root $refs --require-media
```

| 核验 | 能证明什么 | 不能证明什么 |
|---|---|---|
| 默认 `check` | 嵌入快照、分组、时钟、图位、声源、诊断都能复算 | 没有阻断、磁盘媒体齐备 |
| `--strict` | 上述核验通过，且无 `error` | 外部文件确实存在 |
| 显式 `--media-root` | 逐个读取已登记文件，核对容器、大小、SHA-256 | 清单已覆盖所有需求 |
| `--require-media --media-root` | 计划无阻断、必需清单完整且校验时文件一致 | 人脸、造型或音色正确，模型一定接受 |

`--require-audio` 要求每个原署名身份有参考音号；不传时只采用清单已有的适用音频，不改变原对白归属。`--require-media` 不会自行开启参考音频。`export` 只导出指定 G 组；若附加严格或文件检查，门槛按整份计划计算。交接 JSON 不含媒体字节，仅含本组切片、摄影、调度、来源、卡片摘要与图位、所用文件相对路径及可选开场 SVG。只作为音源出现的身份不附带人像提示词。`export` 不产生平台任务号、扣费或提交记录。

清单与指定版本资产包指纹、卡号、卡片修订号关联。支持 PNG、常规 JPEG、静态 WebP，以及 1–2 声道、8–192 kHz、8/16/24/32 位 PCM WAV。文件上限 32 MiB，清单文件合计上限 512 MiB；图片单边上限 16,384 像素，总像素上限 6,400 万。扫描目录最多 100,000 项。只做有限的结构核验，不解码画面或音轨。手工清单可使用安全的相对子目录和正斜杠；拒绝网络地址、绝对路径、上级跳转、设备路径、软链接、硬链接和 Windows 目录重解析点。不要在核验过程中允许其他程序替换目录或文件。摘要不是数字签名。

## 分组、角色和接戏规则

- `max_ms` 默认 15,000，可设 4,000–45,000；`min_ms` 默认 0；`max_shots` 默认 12，可设 1–64；`max_images` 默认 9，可设 1–32；`max_audios` 默认 3，可设 0–16。它们是用户指定的预排限制，并非在线查询的任何模型规格。
- [分组算法](../src/jiang_theatre/production/grouping.py)以完整 C 镜为最小单位，按序覆盖，不跨场或跨集。默认尊重原段。用有界动态规划优先最小化硬违规、过短组数与缺口，再比较组数、切点自然度及长度均衡。图音以唯一键计数，同一身份不同妆造、同一物件不同状态不能合组；若在一个不可拆的 C 镜内已冲突，保留并标错。
- [素材选择](../src/jiang_theatre/production/bindings.py)只读原文片和同版资产，声音从原发言人取，画面从当前主体、对手及明确动作取。电话、VO、纯对白提及、否定和引语不证明人物或物件在镜内。出现待确认身份时保守阻断涉及的场次；同名、别名、跨片断词或复杂省略无法唯一还原时，宁可保留待审，不按旧镜号补齐。
- 图 1 为场景，其后为人物或实际妆造、实物，再按需附开场站位图。相同类别内按首次需要顺序编号。音号独立按人物身份编号。`unresolved` 是无法确定卡片，`unlisted` 是已确定卡片但未列入清单，`listed` 只表示清单声明，`derived` 为本地计算的站位。组首已有两人以上且首片需要人物参考时默认附开场图，`--no-layout` 只移除该图位，不删除接戏状态。
- [边界快照](../src/jiang_theatre/production/boundary.py)保留上一组尚未退出的人物和未移走的物件，加入当前首次已有现场依据的人物，不把入场后的状态当作开场。收尾清除已经离场的人和其随身物。不同场次不继承坐标；换机位不等于人物瞬移。
- 原文片的 `start_ms/end_ms` 是全剧时码，`local_start_ms/local_end_ms` 相对本组开头；`span` 是解析字段内的 Unicode 半开区间。`part` 属于原行，`frame_id` 属于整份调度。`media_index` 是清单内从 1 起的索引，不能用图号代替。Markdown 为便于阅读会规范空白；逐字对照以 JSON 为准。

## Python API 与验收

```python
from jiang_theatre import ProductionOptions, build_production_plan, group_payload

plan = build_production_plan(
    "内 门厅 日\n甲：晚安。\n乙（电话里）：明天见。",
    options=ProductionOptions(require_audio=True),
    strict=True,
)
last = plan.groups[-1].pieces[-1]
assert last.speaker == "乙" and last.channel == "远端" and last.images == (1,)
assert last.audio_number and plan.missing
handoff = group_payload(plan, 1)
```

本地 Windows、Python 3.13.14：0.4.4 基线 918 项，本轮新增 141 项，**1,059 项测试通过**，全项目语句覆盖率 **97%**。Ruff、严格 mypy、Bandit、`pip check` 均通过。对 10 份旧调度分别使用 4 种时长上限、2 种分段策略、2 种音频设置和 2 种站位图设置，320 组检查均保留原 C 镜、片序、台词、声源与毫秒时码。这是守恒检查，不代表所有组合都满足生产门槛。

测试入口：[分组](../tests/test_production_grouping.py)、[计划和篡改拒绝](../tests/test_production_plan.py)、[本地媒体边界](../tests/test_production_media.py)、[CLI 与文件预检](../tests/test_production_cli.py)。0.4.6 新增的[第三部分 F：导演局部修订](DIRECTOR.md)将这份生产计划作为 V1，只在独立的导演本记录变更。
