# 第四部分 A：场景光影与环境照明

**匠之剧场 0.5.0 · 2026-12-27**　[照明计划 1.0](../schemas/lighting-plan.schema.json) · [布光表 1.0](../schemas/light-options.schema.json) · [夜班原稿](../tests/fixtures/illumination.md)

一盏灯放在演员左侧，换到反打机位，灯在画面中可能跑到右侧。这不一定是穿帮。`lighting` 分别记录光源在场地里的位置、从镜头看到的入光方向和人物脸部的受光关系。只有场地位置或照明条件真的改变时，才应考虑移动灯具。

本阶段在[生产计划](PRODUCTION.md)或[当前导演本](DIRECTOR.md)上新增独立照明轨道，不改场次、分组、镜头、台词、图音位或锁。也可由剧本或项目库创建新基线。原 `build` 使用的段级光影算法保持不变。这里不渲染影像、不调度设备、不访问或上传参考媒体。

## 1. 先在《夜班》上复现

在[源码根目录](../README.md#快速开始)安装后运行。完整示例剧本随源码包提供；Wheel 只包含程序。下面的命令使用新目录，避免覆盖旧计划。

```powershell
$py = '.\.venv\Scripts\python.exe'
$src = 'tests/fixtures/illumination.md'
$out = 'output/light-' + [guid]::NewGuid().ToString('N')
& $py -m jiang_theatre lighting plan $src --strict -o "$out/night.json"
& $py -m jiang_theatre lighting check "$out/night.json" --source $src --strict
& $py -m jiang_theatre lighting report "$out/night.json" -o "$out/night.md"
& $py -m jiang_theatre lighting trace "$out/night.json" --shot 10
& $py -m jiang_theatre lighting map "$out/night.json" --frame 5 --at opening -o "$out/before.svg"
& $py -m jiang_theatre lighting map "$out/night.json" --frame 5 --at closing -o "$out/after.svg"
& $py -m jiang_theatre lighting export "$out/night.json" --group 1 --strict -o "$out/g1.json"
```

本例 **2 场、2 组、11 个摄影镜头、12 个原文片、18.755 秒**。场头和动作中提取到 19 条分维度依据，得到 9 个灯态。一个短语可以同时提供光源、开关、方位和色调，不会据此点亮四次。

| 灯态 | 来自哪里 | 现场判断及建议 |
|---|---|---|
| L1 | 场头“内 值班室 夜” | 暂按办公空间顶灯 4300 K 预排，原文没有说顶灯已经打开。 |
| L2 | 第 5 行“左侧的暖色台灯亮起” | 左侧、暖色、亮起有明文；180°、仰角 24°、3000 K、主补 4.2:1 为建议。 |
| L3 | 第 8 行“停电” | 市电不可用，未确定可靠主光；不指定色温、光比、暗部比例或影向。 |
| L4 | 同一行“一片漆黑” | 明确全暗，不自动补光。与单纯断电分开记录。 |
| L5 | 第 9 行“右侧的蜡烛亮起” | 市电仍未恢复，烛光可以独立存在，建议 1900 K。 |
| L6 | 第 11 行“恢复供电” | 按停电前未关的开关状态，先恢复台灯，保留烛光。这是连续性推演，不是测量。 |
| L7 | 同一行“关掉台灯” | 只留烛光。若断电期间已经关掉台灯，复电也不会重开它。 |
| L8 | 第 13 行“外 站台 晨 雾” | 新场独立开始，晨雾环境建议柔和天光。 |
| L9 | 第 15 行“远处车灯亮起” | 车灯只从对应片生效，建议 4900 K。上一片的雾景不提前亮车灯。 |

F5 一片中保留 L2 → L3 → L4，F8 保留 L5 → L6 → L7。文字没有给出开关发生的具体毫秒，所以只标事件顺序。C10 有 F10、F11 两片，应用 `trace --shot 10` 看完整变化，用 `map --frame 11` 画其中一个端点。F 是原文片，不是视频帧号。

## 2. 调整灯位并复核

```powershell
& $py -m jiang_theatre lighting tune "$out/night.json" --scene 1 --key lamp --point 140 460 --elevation 30 --kelvin 3200 --reason '按左侧暖灯落位；停电后不以台灯作主光。' -o "$out/pin.json"
& $py -m jiang_theatre lighting plan $src --options "$out/pin.json" --strict -o "$out/manual.json"
& $py -m jiang_theatre lighting check "$out/manual.json" --source $src --options "$out/pin.json" --strict
& $py -m jiang_theatre lighting diff "$out/night.json" "$out/manual.json" -o "$out/compare.md"
& $py -m jiang_theatre lighting map "$out/manual.json" --frame 4 -o "$out/lamp.svg"
```

`tune` 从照明计划产生独立的布光表，不是直接采用。新表完整替换所选场的设置，保留其他场的设置。由 `plan --options` 明确采用，必须使用原父版本。采用前始终可以另存普通诊断版。若将左侧暖灯设为 `--azimuth 0 --kelvin 6800`，方向和色调都会冲突；`--strict` 返回 2，且不写出错误计划。

| 参数 | 规则 |
|---|---|
| `--scene`、`--reason` | 使用全剧场号，填写设计理由；不对空场配置灯光。 |
| `--key` | `sun` 日光、`sky` 天光、`window` 窗光、`moon` 月光、`ceiling` 顶灯、`lamp` 台灯类、`street` 路灯、`headlights` 车灯、`neon` 霓虹、`screen` 屏幕或投影、`fire` 火光、`candle` 烛光、`flashlight` 手电、`practical` 其他现场灯。 |
| `--point X Y` 或 `--azimuth A` | 二选一。点光使用场地坐标 0–1000 × 0–700；方向光使用从目标朝光源的角度 0–359°。灯位和色温须指定 `--key`。 |
| `--elevation` | 仰角 0–90°，指定灯位时默认 40°。正顶不报水平影向。 |
| `--kelvin` | 光源建议色温，1500–12000 K；不是白平衡或调色参数。明确暖色时高于 4000 K、冷色时低于 5000 K、中性时超出 3600–5200 K 判为冲突。 |
| `--ratio-tenths` | 主光与补光的建议强度比乘以 10，范围 10–160；例如 35 对应 3.5:1。 |
| `--softness`、`--dark-percent` | 阴影柔度 0–100，建议暗部占比 0–99。无可用主光时不套用，100% 暗部只用于明确黑场。 |

方向、色温仅针对选定灯，场级光比、柔度和暗部建议作用于本场有光的阶段。设置不改变原词，也不能越过开关、断电或黑场。用单镜替换图片、改主体或改机位，请先在 [3F](DIRECTOR.md) 中修订，再对新版本布光。人工表绑定 `expected_head`，不会自动套到另一个导演版本。

## 3. 继承已有导演本

```powershell
$parent = 'output/第三部分F-导演修订/0.4.6/V5-停跟拍-导演本.json'
& $py -m jiang_theatre lighting plan --parent $parent --strict -o "$out/keys.json"
& $py -m jiang_theatre lighting check "$out/keys.json" --parent $parent --source tests/fixtures/blocking.md --strict
& $py -m jiang_theatre lighting report "$out/keys.json" -o "$out/keys.md"
```

`--parent` 也接受 0.4.5 的生产计划，此时作为 V1。没有旧例文件时，可参照 [3F 说明](DIRECTOR.md)从源码夹具创建自己的版本。裸剧本与 `--library 库文件 [--id 项目ID]` 会新建基线，可加同源 `--pack`；不得为已有父版本换包。`diff` 只比较同一份 3E 基线的两份照明方案，不跨不同剧本强行对齐。

《还钥匙》V5 的 C5 与 C6 使用同一套建议顶灯，世界方位均为 225°、影向均为 45°，画面则从左侧光变为右前侧光。林晓仍为侧逆光，程舟仍为前侧光。C16 的电话声不是林晓在站台出镜的依据，不给她计算现场人脸受光。V1 与 V5 对比时，0 镜改变场景布光，2 镜改变机位或受光，2 镜改变受光人物或图号，11 镜时码改变，分类可重叠。恢复到 V7 后，逐片照明轨道与 V1 相同，历史摘要仍然不同。

《站台》日晴、夜雨、日晴分别得到日光 5600 K、路灯 3800 K、日光 5600 K 的规则建议。场次重置，但场景卡版本保留。《雨夜对峙》首场暴雨只影响窗外环境层，第二场保留外景原标记并提示核对地下车库顶棚；第三场投影内容不被当作真实天气。其上游仍有 12 个待审生产组，不能通过整份严格校验。

## 4. 数据约定和限制

- **原词与建议分开**：`track.evidence` 按 E 号从 1 起，保存原行、场次、字段、Unicode 半开区间和摘录。场头、动作与现场括注可以提供证据；说出的内容、远端、VO、否定、假设和引用不能直接点灯。未写的时段、内外景或天气保留未知。`Emitter.basis` 说明灯种依据，`placement_basis` 与 `kelvin_basis` 单独标明方向和色温的来源。明示暖灯不代表原文写了 3000 K。
- **照明连续性**：每场独立开始，灯态 L 跨同场 G 组保持。首次明确“亮起”的光源不可提前作为已亮光；重复说明相同状态不新建灯态。跨原文片的短语在末字所在片结算并提示，长对白的现场括注只执行一次。首个可用的明示光源优先，其他明示光源保留为辅助来源；若有合法人工主光按指定优先。没有确证时采用地点和时段建议。市电与手机、蜡烛、手电、应急灯等独立来源分开处理。
- **机位投影**：+X 向右、+Y 向深处，逆时针计角。以机位指向瞄点的向量 `(dx,dy)` 得画面右轴 `(dy,-dx)`；投影到该轴判断左右，入射光与视轴夹角按 22.5°、67.5°、112.5°、157.5° 分为顺、前侧、侧、侧逆、逆光。人脸使用人物朝向而不是瞄点，朝向不足则未知。影向与水平光源方位相差 180°。点光按目标位置重算，正顶没有水平影向。只计算片首与片尾，不模拟灯具高度、照度衰减、镜头遮挡、频闪或实际影长。
- **交接**：`trace` 按 C 镜返回来源和状态；`export` 在本组已有导演交接数据上附加所需灯态及相关证据，不导出整本历史。片内事件只有顺序，没有伪造的触发秒。完整计划内嵌父版本，可能含剧本明文、修订理由和媒体相对路径，外发前请核对隐私。
- **复算与冲突**：普通 `check` 核对重放结果，`--strict` 还要求照明与上游计划无阻断，不证明图片或声音文件齐备。照明层不读取这些文件。摘要不是签名。最多 20,000 条照明依据，另有照明记录和 JSON 文件大小上限，长篇建议按集处理。
- **已知边界**：这是保守的中英文规则系统，不能自动区分每一盏同类灯。多个同类灯的方位变化会提示复核，不同类实景灯同时亮起后笼统“关灯”会阻断。复杂复句、比喻、省略、同义词及部分天气消退描述可能漏检；布光结果须由创作者复核。

## 5. Python 与验收

```python
from jiang_theatre import build_lighting_plan, lighting_group_payload

plan = build_lighting_plan("内 值班室 夜\n（左侧的暖色台灯亮起。）\n甲：晚安。", strict=True)
first = plan.frame(1)
key = plan.state(first.closing.state_id).key
assert key and key.source == "lamp" and key.kelvin == 3000
assert plan.frame(2).opening.state_id == first.closing.state_id
handoff = lighting_group_payload(plan, 1)
```

Windows / Python 3.13.14：以 1,200 项为基线，新增 **141 项**，全工程 **1,341 项通过、语句覆盖率 97%**。Ruff、严格 mypy、Bandit 和 `pip check` 通过。Python 3.11 为静态检查目标，未在 3.11 解释器上实跑。原 23 份 Schema 不变，新增 2 份。

[现场词位测试](../tests/test_illumination_evidence.py) · [几何测试](../tests/test_illumination_geometry.py) · [状态和历史重放测试](../tests/test_illumination_plan.py) · [CLI 测试](../tests/test_illumination_cli.py)

[第四部分 B](GRADING.md) 在本轨道上独立计算情绪曲线与画面影调。4A 不按一句台词的情绪自动移动灯具或改变供电。
