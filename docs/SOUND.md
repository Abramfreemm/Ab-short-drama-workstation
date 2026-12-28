# 第四部分 D · 对白与声音导演

**匠之剧场 0.5.3 · 2026-12-28**　[剧本](../tests/fixtures/sound.md) · [表演层](ACTING.md) · [排时规则](TIMING.md) · [数据契约](CONTRACTS.md)

> 苏禾（低声）：你不是说，最后一班车已经开走了吗？
>
> 方远（停顿，轻声）：我没有走。

在“你不是说”后多停 180 毫秒，能不能不动镜头长度？方远的“停顿”是否已经计算过？电话里的小夏说“别上车”时，能否保留她的声音而不让镜头中的人开口？声音单把这些问题分开处理：**原声源跟着原行，停顿只能使用本片时间，动作行不朗读。**

## 1. 生成声音单

在[已安装的源码仓库](../README.md#快速开始)根目录中执行。默认不覆盖已有文件，复跑时改用新输出目录。

```bash
jiang sound plan tests/fixtures/sound.md --strict -o output/station.json
jiang sound check output/station.json --source tests/fixtures/sound.md --strict
jiang sound report output/station.json -o output/station.md
jiang sound trace output/station.json --shot 11
jiang sound export output/station.json --group 3 --strict -o output/station-g3.json
```

[《站台最后一班车》](../tests/fixtures/sound.md)默认 2 场、4 组、19 镜、19 片，合计 **37.974 秒**。13 片有发声预算，净发声合计 **23.144 秒**。7 处现场提示来自原词，不另外占用时间。

| 片 | 声源与内容 | 导演单处理 |
|---|---|---|
| F1 | 暴雨敲窗，门外传来脚步声 | 保留两处现场提示，不读出动作行。 |
| F2 | 苏禾低声发问 | 按原括注处理，逗号和问号分开定位。 |
| F3 | 方远停顿、轻声说“我没有走。” | 起手共 820 ms，已含停顿；自动重音“没有”。 |
| F4、F13 | 两人沉默、苏禾只写省略号 | 无发声时长，保留原有时间。 |
| F5、F6 | 苏禾 OS、内心独白 | 保留画外声道，区分署名方式。 |
| F7–9 | 方远长句 | 只起声一次，最后一片才计行尾间隔。 |
| F10–12 | 手机铃声、小夏电话、方远屏息 | 电话里的语气不转给现场人物，屏息不叠加新的换气建议。 |
| F14–15 | 黑场后苏禾继续说话 | 黑场不等于静音，不删台词或改声源。 |
| F16–19 | 广播、对讲机、旅客 VO、汽笛 | 区分广播与远端人物，汽笛只作现场原词。 |

## 2. 指定重音并延长一次停顿

```bash
jiang sound tune output/station.json --frame 2 --stress 5 10 --extra-ms 180 --reason "给最后一班车留出转折" -o output/pause.json
jiang sound apply output/station.json --options output/pause.json --strict -o output/station-b.json
jiang sound diff output/station.json output/station-b.json -o output/compare.md
jiang sound check output/station-b.json --source tests/fixtures/sound.md --options output/pause.json --strict
```

`--stress 5 10` 选择整行对白正文 `你不是说，最后一班车已经开走了吗？` 的 `[5:10]`，即“最后一班车”。偏移按 Unicode 字符从 0 计，左闭右开，不含人名、冒号和括注。跨镜时也用原行坐标，不能跨片取词，不能用新文字替换原话。

| F2 时间分配 | 自动 | 调节后 |
|---|---:|---:|
| 起手 | 120 ms | 120 ms |
| 净发声 | 2,856 ms | 2,676 ms |
| 逗号 | 130 ms | 310 ms |
| 问号 | 280 ms | 280 ms |
| 行尾间隔 | 250 ms | 250 ms |
| **总长** | **3,636 ms** | **3,636 ms** |
| 相对自然语速 | 100% | 107% |

`extra_ms` 已包含在调节后的第一处标点时间里，不能再次求和。净发声下限为 1,974 ms，不靠加速相邻台词来换时间。

### 时间不足时怎么办？

```bash
jiang sound tune output/station.json --frame 3 --extra-ms 400 --reason "检验最低可播时长" -o output/over.json
jiang sound apply output/station.json --options output/over.json -o output/review.json
jiang sound check output/review.json --strict
```

最后一条预期退出 **2**。F3 的净发声为 763 ms，下限 527 ms，最多只能让出 236 ms。非严格模式记录 `budget`，**整项不采用**，不自动截成 236 ms。若给 `apply` 加 `--strict`，则拒绝落盘该版本。

## 3. 续声与旧版兼容

```bash
jiang acting plan tests/fixtures/acting.md --strict -o output/letter-actors.json
jiang sound plan --parent output/letter-actors.json --source tests/fixtures/acting.md --strict -o output/letter-sound.json
jiang sound trace output/letter-sound.json --shot 7
```

[《最后一封信》](../tests/fixtures/acting.md)第 9 行拆成 F6–9。F7 拍林晓，却是程舟在画外继续说。四片的发言人和身份不变，第一片计 350 ms 起手，最后一片计 250 ms 行尾间隔。**声音的 F8 接 F7；表演的程舟 F8 接 F6。** 两条接续关系不能混用。即使跨生产组，音号也只是本组的局部索引，不能用音号相同断定发言人相同。

- 优先使用完整 4C `ActingPlan`。`--parent` 兼容 4B、4A、3F 和 3E，缺失的下游层采用默认设置。`--library` 可配 `--id`，裸剧本和项目库可配同源 `--pack`。与 `--parent` 混用这些参数会被拒绝。
- `speaker` 和 `channel` 保留原有记录；`route` 细分现场、OS、VO、待核画外音、电话、无线电、广播、其他远端、未署名和无对白。OS 表示原稿相应标记或内心语，不将所有 O.S. 都解释成心理独白。匿名字幕保留时长，不分配虚构声线。原字幕时间保留在来源追溯中，不当作导演时钟。
- 旧解析器可能把裸署名 `苏禾OS：`、`苏禾VO：` 都存成“画外音”。从剧本建立时核对原稿；只给旧计划时保持 `offscreen`，不猜细类。加 `--source` 核对同版原件可补回后缀。`check --source` 只核验，不修改已存结果。来源摘要与标记用于一致性检查，不是数字签名。

## 4. 修订与回退

```bash
jiang sound tune output/station-b.json --frame 2 --clear -o output/reset.json
jiang sound apply output/station-b.json --options output/reset.json --strict -o output/station-reset.json
jiang sound diff output/station.json output/station-reset.json -o output/reset-diff.md
jiang sound tune output/station.json --line 10 --no-stress --reason "整句不另标重音" -o output/line.json
jiang sound apply output/station.json --options output/line.json --strict -o output/station-line.json
```

- `--line` 指**规范原稿行号**，不是正文序号；`--frame` 指**全局原文片 F**，不是视频帧、镜头 C 或排时镜 T。同一行不能同时设置整行和单片请求。整行请求遇到一片锁镜等限制时整行都不采用。
- `--tone` 可选 `neutral`、`restrained`、`angry`、`choked`、`quiet`、`tense`、`warm`、`question`、`firm`。优先保留原发言人的明确语气；其次参考同一发言人的表演或句式。表演与声音均为计划，不是人物心理事实。
- 每片最多一个重音，人工位置优先，其次取本片完整的正文节拍词，再考虑有效否定词。`--stress START END` 限 1–24 字符，`--no-stress` 取消补充重音。`--extra-ms` 延长本片第一处已计时的标点停顿 1–1,200 ms。这两种定位操作仅支持单片。
- `tune --disable` 关闭所选范围的补充表达；`plan --disable` 关闭全部补充表达。保留台词、原词与排时，不是静音。`--clear` 移除指定范围的人工记录。除清除外需要 `--reason`。每次 `tune` 替换同一目标的整项并保留其他项；`apply` 采用完整调节表，不改写输入。
- 过期表、原稿不符、目标不存在、重音越界直接拒绝；`protected`、`conflict`、`budget`、`no_pause` 在非严格模式保留诊断。`--strict` 同时检查父版本的逻辑阻断，不核验媒体文件。调节表最多 512 项，现场原词最多 20,000 条。

## 5. Python API

```python
from jiang_theatre import SoundEdit, SoundOptions, build_sound_plan

plan = build_sound_plan("内 客厅 夜\n林晚（抬头，眼神冰冷）：周太太，我签。", strict=True)
edit = SoundEdit(frame_id=1, tone="firm", stress=(4, 6), extra_ms=20, reason="重心放在决定上")
options = SoundOptions(expected_context=plan.input_digest, edits=(edit,))
revised = plan.retune(options, strict=True)
assert revised.total_ms == plan.total_ms == 1677
assert revised.frame(1).window.pauses[0].ms == 150
```

### 计算口径与限制

- `起手 + 净发声 + 各标点停顿 + 行尾间隔 + 其他非发声时间 = 生效片长`。相对语速为自然净发声时长除以实际净发声时间，四舍五入为整数百分比。语速是排时参考，不是测得的演员语速。动作行不分配人声预算；明确现场声不虚构录音时刻、音量或音效文件。
- 只在明确的呼吸提示、现有标点或切点条件下给出换气建议，不额外扣时。原稿的断句和起手预算以 3B 为准；模型不替代人判断方言、反讽、嵌套转述、多人抢话或真实音轨重叠。
- 原文、括注、证据和人工理由含明文。外发时优先用 `trace` 和 `export` 核对单镜或单组；这两个视图都不能作为全量计划重新输入。

已核对的声音计划可以直接交给 [4E 视觉风格](STYLE.md)，不必重新编排。

## 6. 验收记录

Windows / Python 3.13.14 本地回归：原 1,560 项加 163 项，共 **1,723 项通过**，语句覆盖率 98%（按整百分比显示）。对上一版正式 Wheel 生成的两份表演计划复算，保留上游数据与时码；既有 29 份 Schema 不变。本次包含跨组续声、修改听者、无署名字幕、跨行引语、呼吸原词、时间下限、锁镜、恢复与调节表过期等用例。

[声音计划 Schema](../schemas/sound-plan.schema.json) · [声音调节表 Schema](../schemas/sound-options.schema.json) · [现场原词测试](../tests/test_soundscape_evidence.py) · [停顿重音测试](../tests/test_soundscape_rhythm.py) · [计划回归](../tests/test_soundscape_plan.py) · [命令行测试](../tests/test_soundscape_cli.py)
