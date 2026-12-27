# 第三部分 B：语速安全、逐集排时与字符追溯

**匠之剧场 0.4.2 · 2026-12-26 · 排时规则 1.0 · [TimingPlan 1.0](../schemas/timing-plan.schema.json)**

这一阶段回答三个问题：台词和动作按自然节奏需要多久？如果整集预算较紧，哪些时间能压缩？每一个排时镜到底用到原文的哪几个字？

排时以 [3A 叙事单元](BEATS.md) 为依据，采用可复算的本地规则。**毫秒是计算精度，不是对真人表演、配音或生成视频的实测精度。** 这里的“最低”是当前规则和切块下的最低值。它既不是配音保证，也不是删词建议。

## 先看一份排时结果

[《雨夜对峙》《股东大会》](../tests/fixtures/rain_night.txt) 使用快节奏，每段上限 8 秒。两集共 27 行解析正文、26 个单元。第一版按 50 秒和 22 秒排时，共 72 秒、12 段、34 个排时镜，最长段 7.638 秒。

| 集 / 方案 | 自然估时 | 最低估时 | 目标上限 | 实际排定 | 差额 | 段数 |
|---|---:|---:|---:|---:|---:|---:|
| 第 1 集，两版相同 | 56.001 | 45.883 | 50.000 | 50.000 | 0 | 8 |
| 第 2 集，可行版 | 23.481 | 19.697 | 22.000 | 22.000 | 0 | 4 |
| 第 2 集，紧预算对照 | 23.481 | 19.697 | 15.000 | 19.697 | 4.697 | 3 |

表中时长均为秒。第 2 集压到 15 秒时，台词和动作至少要 12.317 秒，另有 7.380 秒固定停顿和反应。保留全部内容需要至少 19.697 秒。把这一集改到 22 秒能保留 2.303 秒的可调空间；其他集不会拿来填补差额。

原稿第 8 行由林晚发言，单元 `u6`。即使原句有重复词，也按下标切片，不按文字搜索：

| 排时镜 | 全剧起止时码 | 字符区间 | 对白 |
|---|---|---|---|
| T7 | 00:12.297 → 00:15.647 | `[0,21)` | 但这三年你挪用公款的账，我已经交给经侦了。 |
| T8 | 00:15.647 → 00:18.552 | `[21,39)` | 今天起，欠我的，我会一笔一笔讨回来。 |

两段首尾相接，按原序拼回正好是 39 个字符。开头的表演括注只在首片计一次起手时间，语气可以贯穿整行。第 9 行“你……你说什么？”的反应来自“脸色骤变”，不因为问号忽略括注。

## 复现样本

按 [README](../README.md#快速开始) 安装。在源码包根目录运行以下 PowerShell 命令。每次使用新目录，避免覆盖原有结果。仅安装 Wheel 时，需另备剧本或解压源码包取得随包样本。

```powershell
$py = '.\.venv\Scripts\python.exe'
$run = 'output/timing-' + [guid]::NewGuid().ToString('N')
$src = 'tests/fixtures/rain_night.txt'

# 建一个带历史镜头对照的 3A 计划。已有计划可跳过这两条。
& $py -m jiang_theatre build $src -o "$run/board.json"
& $py -m jiang_theatre beats plan $src --reconcile "$run/board.json" --strict -o "$run/beats.json"

# 只在两集都能满足预算时写出结果。
& $py -m jiang_theatre timing plan --beats "$run/beats.json" --segment-seconds 8 --episode-target 1=50 --episode-target 2=22 --strict -o "$run/fit.json"
& $py -m jiang_theatre timing check "$run/fit.json" --source $src --beats "$run/beats.json" --strict
& $py -m jiang_theatre timing report "$run/fit.json" -o "$run/fit.md"
& $py -m jiang_theatre timing trace "$run/fit.json" --shot 7

# 只修改第二集，普通模式保留预算不足的诊断结果。
& $py -m jiang_theatre timing plan --beats "$run/beats.json" --segment-seconds 8 --episode-target 1=50 --episode-target 2=15 -o "$run/short.json"
& $py -m jiang_theatre timing check "$run/short.json" --source $src --beats "$run/beats.json"
& $py -m jiang_theatre timing report "$run/short.json" -o "$run/short.md"
```

### 直接处理新稿

不需要先生成分镜。下面的[中英混排样本](../tests/fixtures/timing.md)含时间、金额、英文缩写、低声、抢白、哽咽、连续动作、静默和画外音。

```powershell
& $py -m jiang_theatre timing plan tests/fixtures/timing.md --pace-mode standard --segment-seconds 8 --episode-target 1=18 --episode-target 2=14 --strict -o "$run/mix.json"
& $py -m jiang_theatre timing report "$run/mix.json" -o "$run/mix.md"
```

《候车室》和《到站》分别从 21.717、16.662 秒排至 18、14 秒，共 6 段、12 个排时镜。第 6 行的 `1,024.50` 不在千分位和小数点处断开。“脸色骤变，紧张”预留 590 ms，下一片不重复计入。第 7 行“两人沉默”独占 1 秒，拟合后仍为 1 秒。

### 选项和校验范围

- 输入三选一：位置参数 `剧本或规范文档`；`--beats 3A计划`；`--library 本地库 [--id 项目ID]`。项目库只读，省略 ID 用当前项目，不会切换项目。导入文本可用 `--encoding`。
- `--segment-seconds` 是 4–45 秒内可设的**上限**，不是固定时长或最短时长。`--episode-target-seconds` 是每集默认上限，范围 0.001–3600 秒。`--episode-target 集号=秒数` 可指定多次，实际集号不可重复，不能引用不存在的集。秒数最多三位小数，拒绝 NaN、无穷及科学计数法。
- `--pace-mode vertical|standard|horizontal` 与 `--max-dialogue-chars 24..120` 仅调整新计划。没有覆盖的项从项目或 3A 的引擎参数继承，画幅的 `auto` 会解析为具体节奏。未配置时单段 15 秒、每集 180 秒、对白上限 72 字符。旧参数中不足一毫秒的上限余数向下取整。
- `plan --strict` 在任一集预算不足时退出码为 2，不写入计划。普通模式会保留全部原文并标 `feasible=false`，打印所缺时间。正常运行的退出码为 0，不能仅据此判断每集可行。
- `check` 由内嵌的 3A 快照和参数重建整条时间轴；加 `--strict` 同时检查预算。`--source` 从外部原稿重算节拍和来源，不证明资产来源；`--beats` 核对保存的完整 3A 版本，含原镜头和资产摘要。要复核分镜和卡片本身，另对 3A 文件执行 `beats check --source … --result … --pack …`。摘要用来匹配版本，不是数字签名。
- `trace --shot 7` 输出 T7 的每一片，格式为每行一条 JSON，含完整文本、人物、声音方式、括注、时码、规范行、来源和字符区间。`report` 输出可阅读的 Markdown，每片正文预览最多 80 个字符，空白会折叠。原始切片以 JSON 为准。计划、阅读报告和追溯输出都有明文剧本，请妥善保存。

## 计时与切分依据

### 1. 先确定片段，再拟合整集

[切分器](../src/jiang_theatre/timing/splitter.py)在原 `SourceLine.text` 内推进偏移。优先使用句末和分句，再找词间或字符边界。保护常见缩写、英文词、连词、数字、小数、时间和动作短语。没有合适标点时平衡余下片长，避免只剩一两个字。候选片均按自然时长实际测算。只有无法在窗口内找到适合的断点，才强制切分并标注复核。动作行也可拆，单片字符窗口为 256。超长的单词或连续符号可能在词内断开；不承诺完整 Unicode 字素切分。

`span=[start,end]` 是规范正文 `text` 字段的 Python 字符索引，起点计入，终点不计入，不是 UTF-8 字节位置，也不包含单列保存的说话人、冒号和 `emotion` 括注。每行从 0 连续到末尾，不能重复、漏字、交换片序、压缩连续空格。`line_id` 指解析正文，`source_line` 指规范文本，二者不一定相同。

### 2. 估算自然时长和最低时长

[估时器](../src/jiang_theatre/timing/meter.py)使用的数值是可调整的工程预设，并非演员实际语速。

| 节奏 | 中文字/秒 | 英文计时词/秒 | 对白行尾间隔 | 动作基准 | 目标镜长 |
|---|---:|---:|---:|---:|---:|
| 快 `vertical` | 6.2 | 2.790 | 250 ms | 1.15 秒 | 2.1 秒 |
| 标准 `standard` | 5.2 | 2.340 | 500 ms | 1.70 秒 | 2.8 秒 |
| 慢 `horizontal` | 4.3 | 1.935 | 850 ms | 2.50 秒 | 4.0 秒 |

- 汉字、数字逐位、小数点和时间分隔符按读出单位估算，英文按词计算，去缩写点后长于 6 字符的词另加长度权重。混排时分项相加并向上取整。最快按中文 7.6 字/秒、英文 3.2 计时词/秒保护。完整的非静默短句最低 700 ms；不会每次切片都重复补足。
- 常见逗号、冒号、句号、问叹号、省略号分别保留 130、190、240、280、480 ms。片内连续标点取最强停顿。仅对白末片加入一次行尾间隔。
- 只读显式语气括注。哽咽、愤怒或抢白、紧张、低声分别把自然发声部分调为 135%、88%、95%、118%，不可突破最低时长。首片另计 350、70、140、120 ms 的表演起手。3A 的动作行或括注反应命中再预留 450 ms。对白中复述过去动作不视作此刻发生的动作。
- 动作按动词、非空分句和描述密度估时。首个动作取档位基准，后续每个加 40%，复杂动作另加 25%；最低从 500 ms 起算。动作行静默提示每次预留 1 秒；对白括注停顿预留 700 ms，或动作起手 250 ms。这里不解析“沉默十秒”成精确导演指令，也不推断画外音同画面并行重叠。

### 3. 预算分配与分段

[拟合器](../src/jiang_theatre/timing/schedule.py)使用整数毫秒。设全集各片自然值合计为 `N`，最低值合计为 `M`，目标上限为 `B`：

```text
排定时长 = max(M, min(N, B))
尚缺时间 = max(0, M - B)
每片可压缩余量 = 该片自然时长 - 该片最低时长
```

先保留每片最低时长，再按余量比例分配剩余预算。整毫秒取整差用最大余数法分配，余数相同按原序。固定反应和停顿已包含在最低值里。各集独立，空集不补空镜。全剧从 0 连续计时，集顺序按首次登记，同一集内按场次顺序。

对每场的已定时片段，动态规划先最小化段数，再最小化被切开的叙事单元边界，最后平衡时长、减少生硬断点。每段不跨场，装入前检查上限。同段内按单元与目标镜长组合排时镜，镜内可以有多片，不跨单元。优化范围是当前切片序列，不代表所有可能断句方案中的全局最短片长。

### 4. 兼容与边界

[计划契约](../src/jiang_theatre/timing/plan.py)记录 3A 快照和新时间轴。原 `build` 的分段阈值、5 秒补足、已有镜头、光影和资产卡不变。`timing` 只排实际内容，无 5 秒补足；如平台有最短时长、整秒或帧率限制，提交前仍需单独适配。这里不创建视频、不计费、不出摄影机指令。

`beats.shots` 保留旧镜头行级对照。`episodes[].segments[].shots[]` 的 T 编号属于本计划。例：[《站台》](../tests/fixtures/continuity.md)原有 6 个摄影镜头，3B 得到 8 个排时镜；旧第 6 镜中的摔手机出现在新 T7，不能把旧镜头卡片照编号移到 T6。字幕坐标仅用于反查：[字幕样本](../tests/fixtures/imports/station.srt)中的第 2 条字幕位于原文件第 7–8 行、1.2–3 秒，排时 T1 从 0 开始，两种时间不混用。

## Python 调用

```python
from jiang_theatre import EpisodeTarget, TimingOptions, build_timing_plan
from jiang_theatre.importers import read_document

doc = read_document("tests/fixtures/rain_night.txt")
options = TimingOptions(
    segment_ms=8000,
    target_ms=50000,
    targets=(EpisodeTarget(episode=2, target_ms=22000),),
)
plan = build_timing_plan(doc.text, source_map=doc.mapping, options=options, strict=True)
assert plan.total_ms == 72000
assert all(s.duration_ms <= 8000 for s in plan.segments)
assert plan.trace_shot(7)[0].span == (0, 21)
plan.verify_source(doc.text, source_map=doc.mapping)
```

也可传入 `ParseResult` 或 `BeatPlan`。不传 `options` 时从 `engine_options` 或内嵌 3A 参数继承。Python 明确传入的 `TimingOptions` 是整套参数，`targets` 按集号升序排列；命令行只覆盖显式选项。文件读写沿用项目原子非覆盖策略与容量上限，过大的结果会拒绝写出，不会截断。

## 本轮验收

Windows / Python 3.13.14，474 项基线加 134 项新增测试，**608 项通过，语句覆盖率 96%**。Ruff、严格 mypy、Bandit 和 `pip check` 通过。测试覆盖[语速与停顿](../tests/test_timing_meter.py)、[覆盖契约、1 ms 边界、长台词和随机组合](../tests/test_timing_plan.py)及[命令行、项目库和字幕映射](../tests/test_timing_cli.py)。

[第三部分 C：摄影决策](CAMERA.md) 通过 `camera plan --timing` 读取已验证的排时，保留片序、字符范围和各段时长。每个新摄影镜 C 对应一个或多个完整排时镜 T，不能用旧摄影镜号猜测新分配。
