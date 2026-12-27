# 第三部分 A：剧情节拍与叙事单元

**匠之剧场 0.4.1 · 解析引擎 0.3.0 · 节拍规则与数据契约 1.0 · 2026-12-26**

给一份剧本，`beats plan` 按场划分叙事单元，保留对白、动作、人物、声音方式、括注和原词证据。有现成分镜时，可列出每个单元涉及的镜头及对应资产卡。结果独立保存，不改原稿、项目库、分镜或资产包。全程本地处理，不调用模型。

## 先看两个例子

| 样本 | 正文行 | 叙事单元 | 分段 | 镜头 | 核对重点 |
|---|---:|---:|---:|---:|---|
| [雨夜对峙、股东大会](../tests/fixtures/rain_night.txt) · 2 集 3 场 | 27 | 26 | 5 | 26 | 括注、画外音、转折和多对多镜头关系 |
| [站台](../tests/fixtures/continuity.md) · 3 集 3 场 | 9 | 7 | 3 | 6 | 逐镜对照上一阶段修订版资产包 |

**单元不是镜头。** 在雨夜样本第 10、11 行，转身的动作与周衍的回答分成 `u8`、`u9`，两者共用第 8 镜。第 13、14 行走出电梯和掏出手机，合成 `u10`，对应第 9、10 镜。数量相同不意味着一一对应。

**判断可回到原文。** 第 8 行括注里的“撕碎”命中冲突，台词中的“挪用公款”命中揭示；这不是认定指控属实。第 9 行问句本身不计入剧情信号，括注“脸色骤变”仍提供了反应依据。第 6 行画外音中的“一跪”不会被当成当下的可见动作。

《站台》第 17 行“周衍摔碎手机”独立为 `u6`，与第 18 行回答 `u7` 共用第 6 镜。该镜引用损坏版手机 `prop.p5.1.v2`；第 1、2 镜虽然都关联 `u1`，只有第 2 镜引用手机。系统从已核对的镜头清单取卡，不把整个单元的资产复制给每一镜。

## 复现：从剧本到阅读报告

在源码包根目录按 [README](../README.md#快速开始) 安装，使用 PowerShell。输出采用新目录，不覆盖历史结果。

```powershell
$py = '.\.venv\Scripts\python.exe'
$run = 'output/beats-' + [guid]::NewGuid().ToString('N')
$src = 'tests/fixtures/rain_night.txt'

# 只分析剧本，不需要先有分镜。
& $py -m jiang_theatre beats plan $src -o "$run/plan.json"
& $py -m jiang_theatre beats check "$run/plan.json" --source $src

# 有现成分镜时跳过 build，将 --reconcile 指向那份结果。
& $py -m jiang_theatre build $src -o "$run/board.json"
& $py -m jiang_theatre beats plan $src --reconcile "$run/board.json" --strict -o "$run/reconciled.json"
& $py -m jiang_theatre beats check "$run/reconciled.json" --source $src --result "$run/board.json"
& $py -m jiang_theatre beats report "$run/reconciled.json" -o "$run/report.md"
```

如需从本地项目里读取剧本，使用 `--library 库路径 [--id 完整项目ID]` 替换 `beats plan` 的剧本位置参数，省略 ID 使用当前项目，不切换项目。项目参数须与分镜一致；直接指定剧本时优先沿用所给分镜的参数，无分镜则使用引擎默认参数。

### 同时核对《站台》的资产版本

以下命令接着使用上面的 `$run`。用同一份剧本生成分镜和资产，不能把另一部作品的资产包套过来。这里的[身份确认](../tests/fixtures/continuity.review.json)与[美术修订](../tests/fixtures/pack.edits.json)只用于随包样本。

```powershell
$station = 'tests/fixtures/continuity.md'
& $py -m jiang_theatre build $station -o "$run/station-board.json"
& $py -m jiang_theatre pack build $station --review tests/fixtures/continuity.review.json --strict -o "$run/v1.json"
& $py -m jiang_theatre pack build $station --previous "$run/v1.json" --edits tests/fixtures/pack.edits.json --strict -o "$run/v2.json"
& $py -m jiang_theatre beats plan $station --reconcile "$run/station-board.json" --pack "$run/v2.json" --strict -o "$run/station-plan.json"
& $py -m jiang_theatre beats check "$run/station-plan.json" --source $station --result "$run/station-board.json" --pack "$run/v2.json"
& $py -m jiang_theatre beats report "$run/station-plan.json" -o "$run/station.md"
```

### 三种校验各自检查什么

- `beats check 计划` 只检查内部结构，包括单元顺序、正文覆盖、拆分理由、原词切片、镜头引用与关联摘要是否齐全。它不能证明内容来自某份原稿。
- `beats check 计划 --source 原稿` 从原稿复算计划。有分镜或资产时，必须补齐该版的 `--result`、`--pack`。仅传 `--result` 时使用其中保存的解析结果，不等同于回查外部原稿。分镜摘要或资产包指纹改变时，旧计划不会通过复算。
- `beats plan --reconcile 分镜` 会核对解析、映射、引擎版本、集场、段镜顺序和正文覆盖。加 `--strict` 后还按相同参数在内存中重建分镜，逐项比对；例如手改过运镜的结果可做普通对照，但不会被认作未改动的自动稿。资产包须能通过 [pack 的分镜校验](ASSET_PACK.md)，身份待审或冲突会进入警告。`beats` 的严格模式不代替 `pack build --strict` 的身份审核。

## 证据和拆分规则

[节拍词表](../src/jiang_theatre/beats/signals.py)按下表的固定优先级匹配常见中文词与部分英文短语。`primary` 取最高优先级命中，其他依据保存在 `beats`；没有命中时标为 `neutral`（铺陈）。同一词可能命中多类，例如“原来”既表示揭示也表示发现。**规则命中数不是剧情事件数。**

| 标签 | 例词 | 标签 | 例词 |
|---|---|---|---|
| 1. `conflict` 冲突 | 威胁、撕碎、拍桌 | 6. `closure` 收束 | 不会放过、好自为之 |
| 2. `reveal` 揭示 | 其实、真名、这是原件 | 7. `decision` 抉择 | 签字、决定、拒绝 |
| 3. `secret` 秘密与证据 | 证据、隐情、转账截图 | 8. `discovery` 发现 | 发现、找到、听见 |
| 4. `breakdown` 情绪失控 | 哽咽、崩溃、瘫坐 | 9. `reaction` 反应 | 脸色骤变、愣住、震惊 |
| 5. `tender` 温情 | 别怕、陪你、谢谢 | 10. `action` 动作 | 走出、掏出、递给 |

- 每条解析正文只归属一个单元。`source_line` 是规范剧本行号，允许跳过空行、标题和出场表；`line_id` 是从 1 连续编号的动作或台词。`episodes` 和 `scenes` 另存标题、场头与来源；空场不虚构单元。没有任何正文的剧本拒绝生成。
- 同场内切换动作和对白、现场声和画外音、说话人，或遇到未署名对白时另起单元。命中非动作类剧情线索的行独立成单元；其他连续同类正文最多合并 4 行。原文行不因长台词、时间阈值或逗号拆成多条归属记录。
- `field` 区分 `text` 正文和 `emotion` 括注。`span=[start,end]` 是该解析字段内从 0 起算、左闭右开的 Python 字符区间，不是整条原始文件行的字节位置。`excerpt` 记录首个命中词，`count` 为该字段同类命中总数。
- 常见疑问、否定、假设句和引文会被保守过滤。引号可跨同场正文行，至场尾仍未闭合则给出提醒，下一场重新识别。普通括号不是动作证据；对白里提到的动作动词不直接视作可见动作。规则可能漏掉反讽、隐含转折或同句中被过滤的肯定内容，应由导演复核。
- `estimated_seconds` 汇总既有计时模块在未拟合时的估值，取到 0.1 秒。不含分段保底时间，不是成片时长。长台词可以连续出现在多个镜头中；镜头对照只精确到正文行，不能从旧分镜推回每镜读到的具体字词。
- JSON 保留完整解析正文。Markdown 每单元正文最多预览 90 个字符，不代替 JSON。二者都含剧本明文，按私人资料保管。输出沿用原子写入和 JSON 大小、节点限制。

## Python 接口

```python
from jiang_theatre import analyze_pipeline, beat_totals
from jiang_theatre.importers import read_document

doc = read_document("tests/fixtures/rain_night.txt")
analysis = analyze_pipeline(doc.text, source_map=doc.mapping)
assert [s.shot_id for s in analysis.shots_for_lines(10, 11)] == [8]
assert [s.shot_id for s in analysis.shots_for_lines(13, 14)] == [9, 10]
print(beat_totals(analysis.plan))
```

只需要单元时用 `analyze_beats(text, source_map=...)`，已有解析用 `build_beat_plan(parsed, source_map=...)`。已有分镜可传 `result=原结果信封`，有资产包再传 `pack=资产包`。`plan.locate(规范行号)` 返回来源坐标，例如字幕序号和时间、PDF 页码。`analyze_pipeline` 额外运行现有分镜引擎，返回只读的 `plan` 和 `result`，不修改景别、运镜、光影或台词。

## 验收与下一步

Windows / Python 3.13.14：在原有 394 项测试基础上新增 80 项，**474 项通过，全工程语句覆盖率 95%**。Ruff、严格 mypy、Bandit 和 `pip check` 通过。专项覆盖 [词法证据](../tests/test_beat_signals.py)、[单元与分镜契约](../tests/test_beat_plan.py)、[CLI、跨版本和项目库](../tests/test_beat_cli.py)。公开格式见 [BeatPlan Schema](../schemas/beat-plan.schema.json)。

[第三部分 B](TIMING.md) 可通过 `timing plan --beats` 直接读取本阶段计划，按集拟合时长并精确切分每镜字符范围。3A 自身的行级估时和历史镜头关系不改变。
