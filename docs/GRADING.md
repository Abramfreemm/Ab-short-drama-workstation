# 第四部分 B：剧情情绪与动态影调

**匠之剧场 0.5.1 · 2026-12-27**　[影调计划](../schemas/grade-plan.schema.json) · [调节表](../schemas/grade-options.schema.json) · [环境照明](ILLUMINATION.md) · [五部分计划](PYTHON_REWRITE.md)

《留一盏灯》中，林晓从怒吼到轻声安慰，客厅里仍是那盏左侧暖灯。4A 负责灯的来源、位置、开关和投影；4B 只建议怎样表现这段对白的反差、冷暖和暗面。最后一句动作明确关灯，影调建议随之停止。**不新增光源，不把情绪当成改变供电的指令。**

## 1. 跑通《留一盏灯》

在安装了依赖的[源码根目录](../README.md#快速开始)运行。以下 PowerShell 命令使用新建的输出路径；如果选择安装 Wheel，使用 `jiang` 代替 `& $py -m jiang_theatre`，示例剧本另见[源码夹具](../tests/fixtures/grading.md)。不需要平台账号、真实媒体或网络。

```powershell
$py = '.\.venv\Scripts\python.exe'
$src = 'tests/fixtures/grading.md'
$out = 'output/grade-' + [guid]::NewGuid().ToString('N')
& $py -m jiang_theatre lighting plan $src --strict -o "$out/light.json"
& $py -m jiang_theatre grade plan --parent "$out/light.json" --strict -o "$out/auto.json"
& $py -m jiang_theatre grade check "$out/auto.json" --parent "$out/light.json" --source $src --strict
& $py -m jiang_theatre grade report "$out/auto.json" -o "$out/auto.md"
& $py -m jiang_theatre grade chart "$out/auto.json" --scene 1 -o "$out/curve.svg"
& $py -m jiang_theatre grade trace "$out/auto.json" --shot 7
& $py -m jiang_theatre grade export "$out/auto.json" --group 2 --strict -o "$out/g2.json"
```

示例为 1 场、2 个生产组、13 个摄影镜头、13 个原文片，总长 **22.460 秒**。G 表示生产组，C 是摄影镜头，F 是全剧顺序的原文片，不是视频帧；L 为继承的 4A 灯态。横轴按生效毫秒比例绘制。图中的菱形是剧情峰值，强调轨是实际采用的加强建议；“含暗态”只表示片内涉及黑场或主光待核，不给出开关的具体秒数。

| 原文片与结束时码 | 原词提示 | 片尾张力 / 压迫 / 亲密 | 主补光比 | 画面冷暖参考 | 暗部 / 柔度 | 处理 |
|---|---|---:|---:|---:|---:|---|
| F1 · 00:01.150 | 暖灯亮起 | 32 / 28 / 16 | 4.2:1 | 3000 K | 48% / 60% | 遵循灯态变化 |
| F5 · 00:08.339 | 声音发颤、其实 | 71 / 58 / 16 | 6.2:1 | 3281 K | 56% / 49% | 有峰，不额外强调 |
| F7 · 00:12.523 | 怒吼、闭嘴 | 78 / 68 / 10 | **7.1:1** | 3398 K | 59% / 41% | 拉开反差 |
| F9 · 00:15.167 | 哽咽、对不起 | 64 / 53 / 22 | 5.7:1 | 3188 K | 54% / 52% | 有峰，不额外强调 |
| F11 · 00:19.392 | 别怕、我在、谢谢 | 28 / 24 / 60 | **2.7:1** | 2517 K | 43% / 72% | 画面回暖 |
| F13 · 00:22.460 | 关掉台灯、一片漆黑 | 31 / 27 / 28 | — | — | 明确黑场 | 保留 L2 → L3 → L4 |

同一个 L2 仍是 3000 K 的台灯建议，表中的 `look_kelvin` 是画面冷暖的表达参考，不是另一盏灯、设备设定或自动白平衡指令。不要把这些建议当成真实素材的测量结果。

## 2. 人工调整和对照

```powershell
& $py -m jiang_theatre grade tune "$out/auto.json" --frame 5 --pressure 98 --accent request --reason '在说出真话时提前施压' -o "$out/edit.json"
& $py -m jiang_theatre grade plan --parent "$out/light.json" --options "$out/edit.json" --strict -o "$out/manual.json"
& $py -m jiang_theatre grade check "$out/manual.json" --options "$out/edit.json" --strict
& $py -m jiang_theatre grade diff "$out/auto.json" "$out/manual.json" -o "$out/diff.md"
& $py -m jiang_theatre grade chart "$out/manual.json" --scene 1 -o "$out/manual.svg"
& $py -m jiang_theatre grade tune "$out/manual.json" --frame 5 --clear -o "$out/reset.json"
```

`--pressure 98` 设置的是**目标值**。F5 的原词分数仍是 80 / 65 / 16；经平滑后，片尾压迫由 58 升至 85，暗部建议由 56% 增至 64%。额外强调从 F7、F11 改为 F5、F9。因回落有时间，改变一个目标影响 8 个片的片首或片尾，现场灯态和时码变化均为 0。只看片尾可能看不见片首差异，例如本例 F12。

`tune` 只另存表。每次替换同一个 F 的整项设置，保留其余片与全局参数；未填的轴回到原始提示。`--clear` 只删本片的人工记录，不修改任何计划。`--accent off` 禁止该片额外强调，不关闭常规影调；`request` 优先申请强调，但不会跳过约束。未采用的明确请求必须说明原因，诊断版可保存，`--strict` 拒绝写出。普通自动候选落选不是错误。

## 3. 输入、参数与交接

- 首选 `grade plan --parent` 接受完整 4A 计划。也可指定 3E 生产计划或 3F 导演本，程序按当前生效的机位和时钟创建默认 4A 照明，不能恢复未提供的人工灯位。**要保留人工布光，直接传已经采用布光表的 4A 计划。**
- `grade plan 剧本` 和 `grade plan --library 项目库 [--id 项目ID]` 支持同源 `--pack`，建立新的默认时钟，不能代替已排时的父版本。`--options` 与临时全局参数不能同时使用。
- `check` 在读入时重放全部决定，`--source` 核对原稿和来源映射，`--parent` 核对完整照明父版本，`--options` 核对调节表。`--strict` 对整份计划检查人工请求、4A 照明冲突及上游阻断；不检查实际图片、音频是否存在。输出采用原子写入，拒绝覆盖。
- `trace --shot` 输出同一 C 的全部 F 及其来源；`export --group` 在原组导演与照明数据上附加局部 `grading`，只附本组原词和本组人工理由。片首数值已包含同场历史，不扩散其他组对白。完整计划含原稿及修订历史，外发前核对隐私。
- `diff` 要求同一 3E 基线，分别核对情绪目标、曲线、峰值与强调、影调、现场灯态和时码。计数单位是 **F**，不同类别可重叠；只比较机位请用 4A 的 `lighting diff`。

| 全局参数 | 默认 | 允许范围及用途 |
|---|---:|---|
| `--strength` | 75 | 0–100。0 仅算情绪，所有画面参数回到 4A。 |
| `--attack-ms` | 650 | 100–6000，离开中性基线时的时间常数。 |
| `--release-ms` | 1700 | 100–12000，不小于起势时间，控制回落。 |
| `--peak-threshold` | 56 | 40–100，三轴最大值判峰门槛。 |
| `--max-accents` | 2 | 0–8，每场额外强调上限；0 关闭强调但保留常规影调。 |
| `--gap-ms` | 3000 | 0–60000，从前一个强调片结束到下一个开始的净间隔。 |

## 4. 规则如何复算

1. **先找原词，再定位片。** 在原行完整字段中过滤引用、否定、假设和疑问，复用 3A 词表并补充语气。保存字段、原行、行 ID、Unicode 半开区间和原词。跨片短语归末字所在片，现场括注只读一次。电话或画外对白可以影响情绪，不能改变现场灯光。相同类别重复只加一次权重，保留全部词位。无提示基线为 32 / 28 / 16；每轴绝对偏移最大的类别全额计算，其他偏移合计除以 4 向下取整，原始值限制 0–95。人工目标可到 100。
2. **先按时间递推，再择峰。** 片首继承同场上片片尾，换场从中性基线开始。时长 `d` 来自当前生效的毫秒时钟，朝目标移动的幅度为 `|目标−片首| × d / (时间常数+d)`，按最近整数取值，非零差至少走 1 分，不越过目标。三轴最大值达到门槛且高于相邻值时形成峰；连续等高峰只标第一片。三轴曲线本身不借用未来台词，峰值与强调选择使用全场对照，后文可影响前面是否获选。
3. **先算正常影调，再试一次强调。** 以每个 L 的环境参数为锚点；张力与压迫偏高时通常提高反差、加深暗部，亲密偏高时通常回暖、软化阴影。按动态强度缩放。相对 4A 色温的偏移不超过 800 K；明确暖色不超过 4000 K，冷色不低于 5000 K，中性保持 3600–5200 K。人工指定色温、光比、柔度、暗部均逐字段保留。
4. **约束进出两端。** 稳定灯态每秒限制：冷暖参考 240 K，光比 1.2，暗部 8 个百分点，柔度 12 个百分点；按片长折算，至少允许一个最小单位。额外强调必须在下一片结束前能回归常规轨道。若限幅后不能产生额外变化，记 `limited`，不消耗名额。明确请求优先，其次按分数降序和 F 升序，排除同镜、相邻镜或间隔不足者。每场至多 `min(用户上限, ceil(摄影镜数/4))` 次，允许一次也不选。
5. **现场事件优先。** 遇到开关、断电、复电或其他灯态切换，保留全部中间步骤并按 4A 基准落点，不在片内虚构动作秒数。黑场没有色温、光比或柔度，主光待核不推测暗部比例。存在 4A 照明冲突的场次仅显示原基准，不叠加影调。原生产计划尚未审定时仍可预演，但不能严格交接。

[原词规则](../src/jiang_theatre/grading/signals.py) · [曲线计算](../src/jiang_theatre/grading/curve.py) · [参数公式](../src/jiang_theatre/grading/tones.py) · [强调与重放](../src/jiang_theatre/grading/plan.py)

## 5. Python 与验收

```python
from jiang_theatre import build_grade_plan, grade_group_payload

plan = build_grade_plan("内 客厅 夜\n甲（怒吼）：你给我滚出去！", strict=True)
assert plan.frame(1).end.tension > plan.frame(1).start.tension
assert plan.frame(1).closing.state_id == plan.lighting.frame(1).closing.state_id
handoff = grade_group_payload(plan, 1)
assert handoff["kind"] == "jiang-theatre-grade-group"
```

| 验收样本 | 结果 |
|---|---|
| 留一盏灯 | 自动版四峰两强调；人工提前施压、禁用动态、相邻请求冲突及清除恢复均验证。 |
| 雨夜对峙 | 已排时父版 72.000 秒、34 片；第 8 行“撕碎 / 挪用公款”只在 F7 计分，F8 延续回落。12 个上游组仍待审。裸剧本重新建立的时钟为 79.482 秒，不能混作同一版本。 |
| 夜班 | F5 人工张力目标 100，平滑后为 80，额外强调被拒绝，仍进入明确黑场。F8 保留复电再关灯的原始顺序。 |
| 还钥匙 | V1 36.440 秒、V5 36.040 秒；12 个 F 时码变化，不捏造剧情峰值。V7 轨道与 V1 完全一致。 |
| 站台 | 场次重置，第三场摔碎道具在 F8 形成峰值，不沿用前一场夜雨。 |

Windows / Python 3.13.14：旧版 1,341 项，新增 **116 项**，全工程 **1,457 项通过，语句覆盖率 97%**。Ruff、严格 mypy、Bandit、`pip check` 通过。Python 3.11 是静态检查目标；未声称运行过该解释器。25 份旧 Schema 不变，新增 2 份。

[信号测试](../tests/test_grading_signals.py) · [时钟与保护测试](../tests/test_grading_plan.py) · [命令行测试](../tests/test_grading_cli.py) · [SVG 测试](../tests/test_grading_chart.py)

**边界**：词法规则可能漏掉潜台词、讽刺、复杂否定和省略。三轴是剧作提示，不是对演员或真实人物心理的判断。没有通过视频分析或实拍测光验证，不输出实际调色文件、频闪、镜头运动或渲染结果。[第四部分 C](ACTING.md) 读取有效的片尾三轴和灯态，逐人给出可选的表演提示。
