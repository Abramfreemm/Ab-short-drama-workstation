# 第三部分 D：平面调度、视线与轴线核对

**匠之剧场 0.4.4 · 2026-12-27 · [BlockingPlan 1.0](../schemas/blocking-plan.schema.json) · [布局参数](../schemas/blocking-layout.schema.json)**

`blocking` 把[摄影计划](CAMERA.md)还原到每个[排时片](TIMING.md)，回答三个接戏问题：人物从哪里走到哪里，交接之后东西在谁手里，换机位后观众看到的左右关系有没有翻转。它提供二维平面建议和可复算的诊断，不改摄影镜、对白、时码、资产包或项目库。

**先区分证据与安排。** “林晓站在窗边”是剧本明确写出的内容；窗边定在 `(255,565)` 是本版建议，并不是现场测量值。`3D` 是第三部分的第四个子阶段，不代表三维建模。

## 一、复现《还钥匙》

使用源码发行包中的[示例剧本](../tests/fixtures/blocking.md)，在项目根目录启用 Python 3.11+ 环境并按 [README](../README.md#快速开始) 安装。以下为 PowerShell 示例，运行目录随机命名仅为防止覆盖原件，不影响输出内容。

```powershell
$py = '.\.venv\Scripts\python.exe'
$run = 'output/stage-' + [guid]::NewGuid().ToString('N')
$src = 'tests/fixtures/blocking.md'
& $py -m jiang_theatre timing plan $src --pace-mode standard --segment-seconds 8 --strict -o "$run/time.json"
& $py -m jiang_theatre camera plan --timing "$run/time.json" --strict -o "$run/camera.json"
& $py -m jiang_theatre blocking plan --camera "$run/camera.json" --source $src --strict -o "$run/stage.json"
& $py -m jiang_theatre blocking check "$run/stage.json" --camera "$run/camera.json" --source $src --strict
& $py -m jiang_theatre blocking report "$run/stage.json" -o "$run/stage.md"
& $py -m jiang_theatre blocking trace "$run/stage.json" --shot 7
& $py -m jiang_theatre blocking map "$run/stage.json" --shot 7 --step 1 -o "$run/before.svg"
& $py -m jiang_theatre blocking map "$run/stage.json" --shot 7 --step 2 -o "$run/after.svg"
```

结果为 **1 集、2 场、6 段、17 个摄影镜、18 个原文片、36.440 秒**。自动布局未检出空间冲突或提示。按上面的标准节奏复现；直接从剧本执行 `blocking plan` 则采用默认节奏，时长会不同。

| 摄影镜 | 规范行 · 全剧时间 | 本片动作与接戏结果 |
|---|---|---|
| C1 | 4 · 0–1.700 秒 | 林晓已站在窗边，初始位置不被误画成一次行走。值班员虽在出场表中，尚无现场依据，不安排站位。 |
| C3 | 6 · 4.364–6.744 秒 | 程舟走进房间，走到林晓身边；按两个连续落点记录入场与靠近。 |
| C5 → C6 | 8–9 · 10.154–14.560 秒 | 林晓看向程舟，再从林晓肩后拍程舟。机位与上一镜在轴线同侧，屏幕投影仍为林晓在左、程舟在右。 |
| C7 · 片 1 | 10 · 14.560–16.260 秒 | 程舟拿起钥匙。 |
| C7 · 片 2 | 11 · 16.260–17.960 秒 | 钥匙递给林晓。两片共用同一固定机位，不多切一镜。 |
| C9 | 13 · 20.816–23.196 秒 | 林晓走到桌边，钥匙从持有状态转为桌上 `(500,425)`。 |
| C10 → C13 | 14–17 · 23.196–30.018 秒 | 林晓坐下，跨段仍坐着，直到明确站起才走向门口；钥匙不跟着人走。 |
| C14 → C17 | 18–23 · 30.018–36.440 秒 | 林晓离场，原场还剩程舟与桌上钥匙。换到站台后清空场地；电话中的林晓不获得站位。 |

### 同一份输入，只改一个机位

设定 C6 的机位从建议的 `(161,518)` 改到 `(161,612)`。两位人物的 y 都为 565，摄影机从轴线下方移到上方。两版的 C6 都是固定镜；问题发生在 **C5 切到 C6** 的瞬间，不是 C6 内部穿轴。

```powershell
'{"cameras":[{"shot_id":6,"start":{"x":161,"y":612}}]}' | Set-Content -Encoding ascii "$run/other-side.json"
& $py -m jiang_theatre blocking plan --camera "$run/camera.json" --source $src --layout "$run/other-side.json" -o "$run/other.json"
& $py -m jiang_theatre blocking report "$run/other.json" -o "$run/other.md"
& $py -m jiang_theatre blocking map "$run/other.json" --shot 6 -o "$run/other.svg"
# 下面这条预期返回 2：方案内部能复算，但存在未消除的错误。
& $py -m jiang_theatre blocking check "$run/other.json" --strict
```

| 检查项 | 自动方案 | 指定机位的反例 |
|---|---|---|
| 过肩前景 / 主体 | 林晓 / 程舟 | 林晓 / 程舟 |
| 片内轴侧 | −1 → −1 | +1 → +1 |
| 屏幕左 → 右 | 林晓 → 程舟 | 程舟 → 林晓 |
| 诊断 | 无 | `axis_cross`、`screen_flip` |
| 总时长 | 36.440 秒 | 36.440 秒 |

如需恢复，把机位改回 `(161,518)` 或取消这条指定，再另存一版。程序不会擅自移动人工指定的机位来隐藏错误。

## 二、输入、追溯与输出

- **`blocking plan`** 的主输入四选一：剧本或规范文档、`--library 库文件 [--id 项目ID]`、`--timing` 或 `--camera`。需完全保留 3C 切点、景别和运镜时优先使用 `--camera`。从 3B 开始会先按默认摄影参数取景。项目库只读，不切换当前项目。
- **`--source`** 仅用于已有 3B/3C 快照。3A 保留正文但不保存完整出场表；提供原件后，程序比对原文、来源映射与节拍，再抽取姓名词表。未提供时仅从同场现场发言人和可选资产包获得候选姓名。出场表提供词汇，不证明在场。没有可靠姓名的动作会保留提示，不自动指定上一位发言人。
- **`--pack`** 要求 3A 已核对的同一版历史资产包。复核来源、配置、分镜与指纹；同场唯一别名可统一到同一身份。实物借用当前 T 和规范行可定位的版本，不复制同号旧镜的绑定。计划内嵌所采用的包，以便离线复算；它不会写回资产或代替正式绑定。
- **`blocking check`** 复算内嵌计划，可同时带 `--camera`、`--source`、`--pack`、`--layout` 检查外部版本。`plan/check --strict` 另要求所有集预算可行且无空间 `error`；`warning` 保留待人工复核。普通模式可输出含冲突的诊断版，结构损坏或证据不匹配仍会拒绝。严格模式失败不会写出新计划。
- **`blocking trace --shot N`** 以 C 号查询。`steps[]` 每项有原文 `source` 和调度 `frame`，保留 T 号、原文件坐标、原句切片、完整括注与毫秒时码。`part` 是行内片号，`map --step` 则是 C 镜内从 1 起的片序，二者不可混用。
- **`blocking report`** 输出分场、分段的 Markdown 调度表与问题清单。**`blocking map`** 输出不含脚本、外链或外部字体请求的 SVG，默认画当前 C 镜的末片；空心点和路径表示起始位置和移动，实心编号是末位，红虚线是轴线，蓝线是摄影方向，细点线是视线，菱形是道具。持有物图标略作错位方便阅读。

所有结果沿用项目现有的安全读取、非覆盖原子写入、32 MiB 输出上限及 JSON 深度/节点限制。剧本文本、坐标、追溯与内嵌资产包可能含私人信息，勿将真实工程加入公开发行包。摘要用于检查一致性，不是签名或身份认证。

## 三、坐标和连续性规则

### 人物、道具与证据

- 舞台是 `x=0..1000`、`y=0..700` 的整数平面，右方为 +x，布景深处为 +y。朝向从 +x 逆时针计 0–359°，条件不足时留空。门、窗、桌边等取预设落点，未标明的空间尺度不换算成米。布局可以指定首个有依据的出场起点和每个 C 镜的机位起终点；不允许同一场同一身份重复指定或用布局凭空增人。坐标不会增加动作或台词。
- [动作提取](../src/jiang_theatre/blocking/events.py)按原文完整句过滤常见引语、否定、假设、意图，再定位动作及首片表演括注。证据 `span` 是所在 `text` 或 `emotion` 的 Unicode 半开区间。显式操作词与宾语横跨排时片时宁可略过，不提前借用后文。对白内容、电话或 VO 本身不建立现场动作。
- [同场状态](../src/jiang_theatre/blocking/state.py)按原排时片递推，换镜、换段不重置。`placement` 区分 `proposal`、`layout` 与 `inherited`；`framing` 区分取景主体、同框对手和其余在场人物。`gaze_basis` 标明原文、对话建议、继承或无依据。动作主语、对手和注视目标分别处理，看到某人的照片不等于本人入场。
- 姿态有站、坐、跪、躺、蹲与未说明。离开后下一片不再保留该人，未写入场就重新出现会报错。演员携带的物件跟随位置；放在桌上的物件留在原场。多人同时拿起同名物件不被默认为已交接。无绑定时，“协议”等简称仅在同一持有人有唯一匹配时作暂接并报告提示。道具状态表示同场连续性，不证明本镜实际可见。
- 每场上限为 256 个姓名候选、24 个已调度身份、32 个同场跟踪物件；累计调度记录超过 60,000 时要求拆分。规则以中文为主，支持部分英文动作；群演、代词消解和复杂嵌套句需要人工核实。

### 轴线、屏幕顺序与动线

[几何模块](../src/jiang_theatre/blocking/geometry.py)固定双人轴的有向顺序，避免正反打交换说话人时把轴本身倒过来。对人物 A、B 和机位 P，使用 `cross(B−A, P−A)` 的符号判断所在侧。屏幕顺序另算：将人物位置投影到摄影机的右向量 `(dy,−dx)`，按从小到大排序。侧别和左右顺序是两项不同检查；投影并不说明谁被裁掉或遮住。

每条动线按连续线段预演，双方第 i 段同步，较短路径停在末位。每段内人物和摄影机线性插值，叉积是时间的二次函数。检查端点及区间内极值，可识别首尾同侧、途中两次穿轴的路径；同时区分相切、轴端重合与正常同侧。人物距离使用同步时刻的最短间距，而不是只判断两条路径在平面上是否相交。默认人物间距 65，可调 1–200；普通机位与人物间距小于 25 时报告，交接距离大于 180 时提醒。这些数字是建议阈值，不是实际场地安全标准。

[机位规划](../src/jiang_theatre/blocking/rig.py)先按 3C 的构图选取景点和轴侧，必要时在有限的邻近候选中避让。`preferred_side` 为 −1 或 +1，默认 −1。过肩检查前景人物及镜位关系；主观镜优先采用观察者的位置，不为保持轴侧把观察者挪走。主观插镜不会清除上一组对话轴。小弧环绕按弦线预检并给出提示。多个 T 镜合成一个 C 镜时，前一片摄影机终点必须与下一片起点一致。

**限制：**没有实拍素材分析、景深、真实镜头焦距、三维遮挡、布景碰撞或精确步速模拟。动作的片内分配是建议，并非逐帧捕捉。诊断通过代表在所列规则及输入范围内没有检出错误，不等于成片一定连续。[第三部分 E](PRODUCTION.md) 在此基础上完成离线生产分组与素材核验，不提交模型任务。

## 四、Python 与验收

```python
from jiang_theatre import CameraMark, BlockingOptions, Point, TimingOptions
from jiang_theatre import build_camera_plan, build_blocking_plan, blocking_svg
from jiang_theatre.importers import read_document

doc = read_document("tests/fixtures/blocking.md")
cam = build_camera_plan(
    doc.text,
    source_map=doc.mapping,
    timing_options=TimingOptions(segment_ms=8000, pace_mode="standard"),
)
plan = build_blocking_plan(cam, original=doc.text, source_map=doc.mapping, strict=True)
assert [f.props[0].holder for f in plan.trace_shot(7)] == ["程舟", "林晓"]
svg_text = blocking_svg(plan, 7, step=2)

pin = CameraMark(shot_id=6, start=Point(x=161, y=612))
other = build_blocking_plan(
    cam, options=BlockingOptions(cameras=(pin,)), original=doc.text, source_map=doc.mapping
)
assert other.camera == plan.camera and other.error_count == 2
```

Windows / Python 3.13.14：0.4.3 基线 779 项，本次新增 139 项，共 **918 项通过**，全工程语句覆盖率 **97%**（7,950 条，未覆盖 270 条）。Ruff、严格 mypy、Bandit 与 `pip check` 通过。五份历史排时 × 三档密度 × 五个变体 × 两个偏好轴侧，共 150 组逐片比对，台词、时码、演员落点与持物状态保持一致。

回归入口：[动作证据](../tests/test_blocking_events.py)、[几何反例](../tests/test_blocking_geometry.py)、[调度计划与随机序列](../tests/test_blocking_plan.py)、[命令行与只读边界](../tests/test_blocking_cli.py)。
