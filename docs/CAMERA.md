# 第三部分 C：摄影决策与方案对照

**匠之剧场 0.4.3 · 2026-12-27 · 摄影规则 1.0 · [CameraPlan 1.0](../schemas/camera-plan.schema.json)**

摄影层在[逐集排时](TIMING.md)上决定看谁、听谁、用什么景别和机位，以及是否需要运镜。它只生成可复核的拍摄建议，不改写原稿、台词归属、生成分段、总时长、既有分镜或素材绑定。无需联网或模型密钥。

## 先看一处切镜

[雨夜样本](../tests/fixtures/rain_night.txt)第 8 行，林晚边撕协议边说话。3B 把 39 个字符排成两片，摄影层不再拆字：

| 摄影镜 | 全剧时间 | 本镜看到什么 | 本镜听到什么 | 为什么 |
|---|---|---|---|---|
| C7 / T7 | 12.297–15.647 秒 | 协议，侧面特写，固定 | 林晚画外续声，原句 `[0,21)` | “把协议一页页撕碎”写在首片括注里。画面切到手中的物件，林晚继续说。 |
| C8 / T8 | 15.647–18.552 秒 | 林晚，侧面近景，缓推 | 林晚同期，原句 `[21,39)` | 括注动作只做一次。接回说话人，在后半句收紧画面。 |
| C9 / T9 | 18.552–20.730 秒 | 周美云，侧面特写，固定 | 周美云同期：“你……你说什么？” | “脸色骤变”是本行表演依据。上镜已经缓推，反应镜保持稳定。 |

**画外续声不是改成旁白。** C7 仍是林晚的现场对白，只是画面没有对着说话人的嘴。原稿标为内心 OS、V.O. 的声音则保留 `vo`，不据此安排人物正脸。

### 同一条时间轴，两种节奏

这份排时有 2 集、3 场、12 个生成段和 34 个 T 镜。第 1 集 50 秒，第 2 集 22 秒，每段上限 8 秒。仅切换 `density` 后：

| 方案 | 摄影镜数 | 总时长 | 第 16 行的处理 |
|---|---:|---:|---|
| 自动 `auto` | 34 | 72.000 秒 | C15 先拍林晚和周衍；C16 留在听者周衍身上，林晚接着说“让我签的字”。 |
| 舒展 `sparse` | 31 | 72.000 秒 | C15 合并 T15–T16，双人镜保持到整句结束，时码仍是 29.078–33.526 秒。 |

舒展版还合并 T18–T19 与 T30–T31。虽然此后 C 号顺延，只有 6 个 T 镜所在的摄影安排改变。比较以 T 号为准，不把重编号当成改戏。仅切换 `variant` 时，在原有合法构图中选择另一版，不改变主体、说话人、密度、词位或时码。不同编号不是不同结果的保证。

## 运行方法

按 [README](../README.md#快速开始) 安装，在源码包根目录使用 PowerShell。只装 Wheel 时需另备样本。命令每次创建新输出目录，不覆盖旧文件。

```powershell
$py = '.\.venv\Scripts\python.exe'
$run = 'output/camera-' + [guid]::NewGuid().ToString('N')
$src = 'tests/fixtures/rain_night.txt'

# 若已有 0.4.2 排时，可直接从 camera plan 开始。
& $py -m jiang_theatre build $src -o "$run/board.json"
& $py -m jiang_theatre beats plan $src --reconcile "$run/board.json" --strict -o "$run/beats.json"
& $py -m jiang_theatre timing plan --beats "$run/beats.json" --segment-seconds 8 --episode-target 1=50 --episode-target 2=22 --strict -o "$run/time.json"

& $py -m jiang_theatre camera plan --timing "$run/time.json" --strict -o "$run/a.json"
& $py -m jiang_theatre camera check "$run/a.json" --timing "$run/time.json" --source $src --strict
& $py -m jiang_theatre camera report "$run/a.json" -o "$run/a.md"
& $py -m jiang_theatre camera trace "$run/a.json" --shot 7

# 只改剪切密度，再单独比较相同密度下的机位变体。
& $py -m jiang_theatre camera plan --timing "$run/time.json" --density sparse --strict -o "$run/held.json"
& $py -m jiang_theatre camera diff "$run/a.json" "$run/held.json" -o "$run/density.md"
& $py -m jiang_theatre camera plan --timing "$run/time.json" --variant 2 --strict -o "$run/b.json"
& $py -m jiang_theatre camera diff "$run/a.json" "$run/b.json" -o "$run/variant.md"
```

### 输入与命令

- `camera plan` 输入四选一：`--timing` 读取完整 3B 计划；`--beats` 从 3A 重新排时；位置参数读剧本或规范文档；`--library 库路径 [--id 项目ID]` 只读本地快照并使用其配置。省略项目 ID 时不切换当前项目。使用自定义段长或逐集预算时，应先用 `timing plan` 保存，再明确传入 `--timing`。
- `--variant` 为 1–1000 的整数，默认 1。`--seed` 只覆盖本次摄影种子，省略沿用原引擎种子。密度可选 `dense`、`auto`（默认）、`sparse`。没有覆盖已存排时参数的选项。
- `camera check` 重新验证内嵌时间轴、切片、原文区间和摄影决策。`--timing` 另比对外部 3B 快照；`--source` 重读原稿核对文本、来源坐标与节拍；`--pack` 核对 3A 的历史资产包。外部字幕即使正文相同，只要时间或来源变了也不视为同一份原件。
- `plan`、`check` 的 `--strict` 要求每集预算可行。普通模式允许诊断超时计划，保留原警告，不删词或二次加速。数据错误或不满足严格条件返回 2。
- `camera trace --shot 7` 查询 C7，返回 `camera` 和 `pieces`。`pieces[].shot_id` 是 T 号，含原说话人、声音方式、完整台词、括注、字符区间、规范行与原始文档位置。选用匹配包时还返回逐 T 的 `candidates`。`camera report` 只预览每镜前 90 个字符，折叠空白；精确文本以追溯或计划为准。
- `camera diff` 只允许比较同一份完整排时。差异字段为切点、目的、主体、声音呈现、景别、机位、运镜。仅摄影理由或顺延的编号不算内容变化。快照摘要校验版本一致性，不是数字签名。

### 两个补充例子

[《雾散之前》](../tests/fixtures/camera.md) 用标准节奏展示双人关系、反打、听者、物件特写、主观机位、跟拍与远端声音。共 44.295 秒，4 个生成段，17 个摄影镜。C4 从程舟肩后拍林晓，C5 切到程舟听话，声源仍是林晓；C8 看到程舟放下钥匙，C9 才依据林晓的视线给钥匙主观镜。第二场电话声不沿用码头的对手关系。

```powershell
& $py -m jiang_theatre timing plan tests/fixtures/camera.md --pace-mode standard --strict -o "$run/fog-time.json"
& $py -m jiang_theatre camera plan --timing "$run/fog-time.json" --strict -o "$run/fog.json"
& $py -m jiang_theatre camera report "$run/fog.json" -o "$run/fog.md"
```

[《站台》](../tests/fixtures/continuity.md) 旧 `build` 有 6 个摄影镜，3B 有 8 个 T 镜，自动方案有 8 个 C 镜。手机未损坏版 `prop.p5.1.v1` 可在 T2、T4 查阅；T5 只是保安在对白中提及，T6 是换衣，不应借用旧 6 镜的手机。T7 才有“周衍摔碎手机”，对应 `prop.p5.1.v2`。

```powershell
$station = 'tests/fixtures/continuity.md'
& $py -m jiang_theatre build $station -o "$run/station-board.json"
& $py -m jiang_theatre pack build $station --review tests/fixtures/continuity.review.json --strict -o "$run/v1.json"
& $py -m jiang_theatre pack build $station --previous "$run/v1.json" --edits tests/fixtures/pack.edits.json --strict -o "$run/v2.json"
& $py -m jiang_theatre beats plan $station --reconcile "$run/station-board.json" --pack "$run/v2.json" --strict -o "$run/station-beats.json"
& $py -m jiang_theatre timing plan --beats "$run/station-beats.json" --segment-seconds 8 --strict -o "$run/station-time.json"
& $py -m jiang_theatre camera plan --timing "$run/station-time.json" --strict -o "$run/station.json"
& $py -m jiang_theatre camera report "$run/station.json" --pack "$run/v2.json" -o "$run/station.md"
& $py -m jiang_theatre camera trace "$run/station.json" --shot 7 --pack "$run/v2.json"
```

## 规则和工程边界

### 镜号、密度与证据

旧分镜的镜号、3B 的 T 镜号与 3C 的 C 镜号是三套编号。每个 C 镜只能引用同一集、同一场、同一生成段、同一叙事单元内的连续完整 T 镜。全剧 T 号按原序恰好覆盖一次。以首个 T 的起点、末个 T 的终点为摄影时码，单位为整数毫秒。不能在一条尚未切开的 T 镜内凭空插入额外摄影镜。

- 紧凑：每个 T 独立成镜。自动：同单元的短尾或未完句可合镜，合并后最多为节奏预设目标镜长的两倍。舒展：允许更长持镜，合并上限取目标镜长四倍与 12 秒中较短者。已有单个 T 不因这个合并条件而被截断。
- 合并前先检查声源、括注、动作主体和剧情事件。对手出现、操作道具、明显反应或转折等线索会阻止跨该处合镜。切换密度不保证每场的镜数都变化。
- [线索扫描](../src/jiang_theatre/camera/cues.py)先在完整句子中过滤常见的否定、假设、引语、意图与想象，再按字符偏移分配到完整包含该词的 3B 切片。每个 T 每类最多保留 3 条代表性依据。场头线索只在首镜，括注动作只在首片；远端、背向等持续限制贯穿对应对白。`span` 是原解析字段内的 Python `[start,end)`，不含说话人前缀。对白中的“手机”不能直接当作眼前实物。

### 主体、机位与运镜

[主体选择](../src/jiang_theatre/camera/coverage.py)把 `focus`（画面）与 `speaker`（声源）分开。只有当前场内有字面依据的名字才可作动作主体。相邻两人的现场对白允许建议关系镜或反打；上下文最多保留最近两人，对手离上一轮发言结束不超过 6 秒。切场、动作行、远端、匿名、自言自语、进退场、背向等会清理配对；第三位发言人会打断机械的正反打。当前括注明确直接看向某位同场人物时，以该词位为依据，不把“看向某人的座位”当作看到本人。

[摄影语法](../src/jiang_theatre/camera/grammar.py)先约束可选范围，再使用稳定种子与变体号选择。支持大远景到大特写七档景别，平视、俯拍、仰拍、侧面、过肩、主观与背面七类机位。过肩要求对手依据；物件主观视角需有观察者、视线和目标。新场先交代环境或人物关系，不额外占用时长。若全场只有一个排时镜，可让关键反应、实物操作或静默承担开场。

短于 1.8 秒的镜头固定。跟拍需可见位移，缓推、横移及后拉另受镜长和剧情限制；双人长镜有合适节拍才可建议小弧环绕。同场不连续安排两次运动，每个生成段最多两次运镜；场尾收稳。相邻同主体优先换机位，机位受限时调整取景范围。[第三部分 D](BLOCKING.md) 以此方案为输入检查平面轴线、人物投影与路径；仍不模拟真实三维遮挡和镜头光学。

[资产核对](../src/jiang_theatre/camera/references.py)要求输入排时已通过 3A 关联原包。先核对包指纹、分镜摘要、来源、参数及历史引用，再按新 T 镜内的原行和切片过滤候选。人物、妆造依据明确发言或字面提及；道具只接受动作或首片括注中可唯一定位的版本。绝不按相同镜号移植旧卡。候选不是画面可见性证明，也不自动绑定。多义词、人物别名、复合动作和含否定的长句仍可能漏检，须人工复核。

## Python API

```python
from jiang_theatre import CameraOptions, TimingOptions, build_camera_plan, build_timing_plan
from jiang_theatre.importers import read_document

doc = read_document("tests/fixtures/camera.md")
timing = build_timing_plan(
    doc.text, source_map=doc.mapping, options=TimingOptions(pace_mode="standard")
)
plan = build_camera_plan(timing, options=CameraOptions(density="dense"), strict=True)
plan.verify_timing(timing)
assert plan.total_ms == 44295
assert plan.shots[4].focus.label == "程舟"
assert plan.trace_shot(5)[0].speaker == "林晓"
assert plan.shots[8].angle == "主观"
```

也可以传入规范文本、`ParseResult` 或 `BeatPlan`。已传 `TimingPlan` 时不接受替换映射或排时选项。`camera_markdown(plan, pack=...)`、`compare_camera_plans(a, b)` 和 `camera_diff_markdown(a, b)` 提供只读报告与对照。计划、追溯和报告都包含剧本明文，请按私人材料保管。文件沿用大小、节点、格式检查及非覆盖写入策略。

## 本轮验收

Windows / Python 3.13.14：原有 608 项加本轮 171 项，**779 项测试通过，工程语句覆盖率 96%**。Ruff、严格 mypy、Bandit、`pip check` 通过。使用 5 份 3B 排时 × 3 档密度 × 5 个变体号，逐片比对时间、原词、字符区间、声音方式和发言人，75 组一致。专项测试见[摄影决策与契约](../tests/test_camera_plan.py)、[可见线索](../tests/test_camera_cues.py)、[资产候选](../tests/test_camera_references.py)和[命令行](../tests/test_camera_cli.py)。
