# 第四部分 C · 人物表演与微表情

**匠之剧场 0.5.2 · 2026-12-28**　[原稿](../tests/fixtures/acting.md) · [表演计划](../schemas/acting-plan.schema.json) · [调节表](../schemas/acting-options.schema.json) · [上游影调](GRADING.md)

《最后一封信》第 9 行，程舟哽咽着说出自己早就认出了笔迹。说到“那年冬天”，摄影机转向林晓。画面里应该是林晓的反应，但声音和“哽咽”这个原词仍然属于程舟。切回程舟时，表演要接上，不能重新起一次哽咽。

`acting` 从当前生效的导演本读取声音、取景、图位和调度，从环境照明读取暗态，从影调读取三轴。它给出可选的拍摄建议，不改写原文，不驱动人物或灯具，不合成声音、动画或视频。

## 1. 复现听者镜

按[快速开始](../README.md#快速开始)安装并激活环境，在仓库根目录按顺序执行。默认不覆盖文件，再次执行请改用新目录。

```bash
jiang grade plan tests/fixtures/acting.md --strict -o output/grade-4c.json
jiang acting plan --parent output/grade-4c.json --strict -o output/actors.json
jiang acting check output/actors.json --parent output/grade-4c.json --source tests/fixtures/acting.md --strict
jiang acting report output/actors.json -o output/actors.md
jiang acting trace output/actors.json --shot 7
jiang acting export output/actors.json --group 2 --strict -o output/actors-g2.json
```

默认样例共 **2 场、4 组、18 镜、18 片、31.799 秒**。9 处表演原词与 5 条补充建议分别保存。镜号 C、组号 G 和原文片 F 从 1 起。本例恰好每镜一片，其他剧本可以一镜多片。`--frame` 使用 F 号，不是视频帧号。

| 原片 | 声音 / 取景 | 原文和接戏依据 | 自动补充 |
|---|---|---|---|
| F3 | 程舟入场 | 片首不在场，片尾已入场，保留走位 | 不另起动作 |
| F4 | 程舟同期，林晓同框 | 程舟“看向林晓，低声”；林晓是对象 | 不把程舟的眼神转给林晓 |
| F5 | 林晓同期 | “屏住呼吸”占用呼吸通道 | 不改成深呼吸 |
| F6 | 程舟同期近景 | “哽咽”只记一次 | 眨眼稍慢，呼气带一点颤动 |
| F7 | 程舟画外续声，林晓近景 | 声音保留；林晓是听者 | 眨眼节奏放匀 |
| F8–9 | 程舟同期特写 | 分别接 F6、F8 | 不重复起动作 |
| F10 | 林晓反应镜 | “愣住”保留 | 上眼睑微抬 |
| F11 | 林晓轻声安慰 | 特写收束幅度 | 眉间轻轻舒展 |
| F13 | 程舟离场 | 片尾不再在场 | 不追加动作 |
| F16 | 林晓同期，明确黑场 | “眼眶泛红”仍可追溯 | 不要求画面看清眼神 |
| F17 | 小满电话声 | 仅远端声音，无现场人物图位 | 不虚构面部表演 |

## 2. 只改 F7 的林晓

```bash
jiang acting tune output/actors.json --frame 7 --actor 林晓 --tone shock --intensity 46 --reason "听到旧信时短暂停顿" -o output/actor-edit.json
jiang acting plan --parent output/grade-4c.json --options output/actor-edit.json --strict -o output/actors-b.json
jiang acting diff output/actors.json output/actors-b.json -o output/acting-diff.md
jiang acting tune output/actors-b.json --frame 7 --actor 林晓 --clear -o output/actor-reset.json
```

这次修改仅改变 F7。林晓由“眨眼节奏放匀”改为“短促地眨一次眼、呼气稍顿”。程舟仍说原台词，F8 继续接 F6。`tune` 只另存设置，不会直接采用；用 `plan --options` 采用清除后的表即可恢复自动轨道。没有变更的重复制表会被拒绝。

| 选项 | 含义 |
|---|---|
| `--actor`、`--frame` | 指定报告中的规范姓名和全局 F 号，不使用声音别名或组内图号。 |
| `--tone` | `anger` 愤怒、`fear` 惊惧、`shock` 惊讶、`sorrow` 伤感、`warmth` 温情、`restraint` 克制、`neutral` 中性留白。 |
| `--intensity` | 0–100 的整数。0 不追加表演；强度本身不指定情绪方向。为无依据的中性人物主动加戏时需要同时选倾向和足够强度。 |
| `--suppress` | 禁止 `expression` 表情、`eyes` 眼神、`breath` 呼吸或 `body` 肢体中的一个通道；可多次指定，不用其他通道补足。 |
| `tune --disable` | 关闭此片此人的全部补充建议，不删除原文。不能和其他调节并用。 |
| `plan --disable` | 全剧只核对原词、角色与接续，保留调度，不新增建议。不能与 `--options` 并用。 |
| `tune --clear` | 清除该人该片的人工记录，保留其他片。除清除外需写明 `--reason`，理由不作为剧本指令。 |

一项调节完整替换同片同人的旧项。身份不存在、表格过期或同片同人重复时直接拒绝。原文冲突、受保护、没有可用通道的请求，在普通计划中保留问题而不部分应用；严格模式拒绝整个输出。禁止通道和关闭建议不等于抹去原稿动作。

### 反例：要求在黑场里加表演

```bash
jiang acting tune output/actors.json --frame 16 --actor 林晓 --intensity 90 --reason "黑场保护反例" -o output/dark-edit.json
jiang acting plan --parent output/grade-4c.json --options output/dark-edit.json -o output/dark-review.json
jiang acting check output/dark-review.json --strict
```

最后一条预期返回 **2**，不是程序崩溃。F16 仍保留“眼眶泛红”原词，`track.issues` 标记 `protected`，不输出新增动作。不要用反例覆盖正式计划。

## 3. 规则与边界

1. **人物归属。** 使用 `DirectorBook.current` 的本片人物图位与调度取景交集。图位按人物身份卡匹配，即使画面用的是妆造卡也不改变身份。只有同时出现在调度和该片图位中的角色才有表演记录。道具特写、环境镜、声音名册和前镜在场均不能单独推出脸部可见。`present_start/end` 表示调度端点，不表示人物一定可辨认。
2. **区分事实和建议。** 从动作正文与现场括注提取中英文明确原词。原词位置是原字段 Unicode 半开区间，跨片词归末字所在片，括注仅首片。拒绝把普通对白内容、引用、否定、假设、电话和 VO 当成现场事实。`tone` 是规则解释，不是原文指明的心理状态；发言人可使用 4B 对白信号推定，听者和对手采用单独的反应建议。动机在这里仅指本镜任务，不推测隐秘意图。
3. **限制补充。** 三轴各取相对 32 / 28 / 16 基线的正向增量，占该轴剩余空间的百分比，取最大值；听者乘 0.8，同框对手乘 0.5，特写类再乘 0.75，逐步向下取整。强度小于 12 或中性时留白，达到 40 才考虑第二项。远景类只给肢体建议；特写、同框对手、入场或不超过 800 毫秒的短片最多一项。原文动作与调度先占通道和预算。背面与过肩前景不补眼神、表情或呼吸。
4. **同句接续。** 同行同一身份可跨组、跨镜和听者切换继承。若首片拍听者，发言人的明示括注仍作为后续切回依据，不把它转给听者。换行或进退场重置接续；单片改动不成为下一片的事实。明确黑场、主光待核、涉及暗态的切换片、照明冲突、无身份卡、归属不明、锁镜和离场片均停止补充。原词单独保留。复杂代词、多人长句、隐含情绪或未收录表达可能漏识别，需人工复核。
5. **输入和校验。** 首选完整 `GradePlan`，调节表绑定 `expected_context = grade.context_digest`；`--parent` 也接受 4A、3F、3E，缺失层按默认值计算。裸剧本或 `--library` 可加同源 `--pack`，不能代替已确认的父版本。`check` 重放全部决定；`--strict` 另检查整份人工请求和上游阻断，不核验真实媒体。最多 20,000 条原词、512 项人工记录，超限请按集处理。
6. **交接。** `trace` 用 C 号，`export` 用 G 号，只附对应片和局部调节理由。`cue_numbers`、`event_numbers` 从 1 起指向本片原词和调度事件。`diff` 限同一份 3E 基线。完整计划含剧本、父版本和人工理由，外发前请检查隐私。摘要用于一致性检查，不是签名。

## 4. Python API

```python
from jiang_theatre import build_acting_plan, acting_group_payload

plan = build_acting_plan("内 客厅 夜\n甲（怒吼）：你给我滚出去！", strict=True)
assert plan.frame(1).actors[0].role == "speaker"
assert plan.frame(1).cues[0].excerpt == "怒吼"
assert acting_group_payload(plan, 1)["kind"] == "jiang-theatre-acting-group"
```

本地验收（Windows / Python 3.13.14）：原 1,457 项加 103 项，合计 **1,560 项通过，全工程语句覆盖率 97%**。旧 27 份契约不变，新增两份。验证包括改拍听者、过肩前景、锁镜、在场姿态、姓名别名、跨组接续、无卡诊断、暗态、撤销、过期表和不可信输入。

[原词归属测试](../tests/test_acting_evidence.py) · [景别和强度测试](../tests/test_acting_directions.py) · [跨版本与保护测试](../tests/test_acting_plan.py) · [命令行测试](../tests/test_acting_cli.py)

下一阶段 [4D](ROADMAP.md) 处理对白和声音导演；4C 只记录原声道与表演依据，不修改声音或时长。
