# 第二部分 D：人物别名、资产身份与跨集连续性

**匠之剧场 0.3.0 · 2026-12-26**

`assets` 回答「手机这个词在哪些行出现」，`continuity` 则记录「哪次出现可能是同一部手机，确认后它上次在谁手里」。两种结果独立。跨场同名人物、不同称谓和同类道具都不会仅凭相似性合并。报告由本地规则生成，不调用模型，不改剧本、分镜或项目库。

## 1. 先跑三集示例

在工程根目录使用 PowerShell。新环境先按 [README](../README.md#快速开始) 安装。每次使用新目录，避免覆盖旧确认表。

```powershell
$py = '.\.venv\Scripts\python.exe'
$run = 'output/continuity-' + [guid]::NewGuid().ToString('N')
$src = 'tests/fixtures/continuity.md'
& $py -m jiang_theatre continuity $src -o "$run/initial.json"
& $py -m jiang_theatre continuity $src --template -o "$run/review.json"
& $py -m jiang_theatre continuity $src --review tests/fixtures/continuity.review.json -o "$run/checked.json"
```

第三条使用[随包示例决定](../tests/fixtures/continuity.review.json)，不是系统自动确认，也不是对你的剧本做出的决定。可对照[三集样本](../tests/fixtures/continuity.md)查看结果：

| 指标 | 首次分析 | 套用示例决定后 |
|---|---:|---:|
| 人物观察组 | 8 | 4 |
| 道具观察组 | 4 | 2 |
| 场次 / 空间 / 环境版本 | 3 / 1 / 2 | 3 / 1 / 2 |
| 待核对关系 | 7 | 0 |
| 连续性警告 | 0 | 0 |

这些是**观察分组数**，不是对实际人数或实物件数的断言。第 12 行台词中的手机没有出镜证据，保留为独立提及，不能据此认定现场有第二部手机。初次报告没有警告，也不表示所有跨集关系都已检查。

### 跟一条状态走一遍

- 第 1 集第 4 行，林晚身穿白衬衫、左手受伤。第 2 集第 10 行有明确别名线索，示例决定把林小姐与林晚关联。第 3 集「林总」来自人工设定，不是从同姓直接推断。
- 第 3 集第 16 行改穿黑色风衣。服装依据更新为第 16 行；没有新的伤势证据，左手受伤仍引用第 4 行。这是连续性假设，不代表第三集又发生一次受伤。
- 第 5 行林晚拿起手机，第 11 行林小姐递给周衍，第 17 行周衍摔碎手机。确认三次动作指向同一件实物后，最后记录保留持有人周衍（第 11 行）及损坏状态（第 17 行）。
- 两个「保安」被示例表明确标记为不同人物。站台第 1、3 集复用日晴版本，第 2 集为夜雨版本。

## 2. 处理自己的剧本

输入为**同一份包含多集的文档**，可用[已支持的格式](MULTIFORMAT_IMPORT.md)、规范文档 JSON 或项目库中的单个项目。不把不同文件或不同项目自动串成一部剧。

```powershell
& $py -m jiang_theatre continuity '我的剧本.docx' --template -o "$run/my-review.json"
# 手动核对并保存 my-review.json 后再执行：
& $py -m jiang_theatre continuity '我的剧本.docx' --review "$run/my-review.json" -o "$run/my-report.json"
# 从已有项目库读取当前项目；可追加 --id 完整项目ID
& $py -m jiang_theatre continuity --library 'output/library.json' -o "$run/current.json"
```

同一份模板允许分批确认。建议只修改 `decision` 和 `note`：

```json
{"left":"c1.1","right":"c2.1","decision":"same","note":"核对第10行，林小姐是林晚。"}
```

| 决定 | 意义 |
|---|---|
| `pending` | 不作决定，不主动建立或排除关联。其他已确认关系仍可间接连接这两项。 |
| `same` | 确认为同一人或同一件实物，关联具有传递性。 |
| `different` | 明确区分；与任意直接或间接的 `same` 链冲突时拒绝整份决定。 |

系统遗漏的称谓可从初始报告中查两个观察 ID，在确认表的 `decisions` 数组追加一对同类 ID。撤销时编辑原决定，不要再附一条相反决定。使用 `--review 旧确认表 --template -o 新确认表` 可保留已决定项并刷新待审列表。模板是独立文件，请和报告一并保存。程序不验证操作者身份，`note` 是人工备注，不是剧本事实。

如果输入正文、来源映射（如字幕时间）或引擎版本变化，旧表会被拒绝。重新导出表并复核，不要替换摘要硬套旧决定。未知 ID、跨人物/道具类型、反向重复决定、互斥冲突或不符合 JSON 契约时不落盘；已有输出也不覆盖。

## 3. 怎样阅读报告

- `identities[].observations`：人物 ID `c场序.场内序号`，道具 ID `p规范行号.出现序号`。如 `p5.1` 是第 5 行的第 1 个道具词位。动作括注先于台词处理；`span` 是相应正文或括注中的 Python 字符区间，左闭右开、从 0 开始。同一句里两次「手机」有两个 ID。合并后的身份 ID 取最早的观察 ID，所有原观察仍保留。
- `references`：`cast` 是出场表，`speaker` 是说话人，`direction` 是表演括注，`action` 是动作，`dialogue` 是台词提及。`source_line` 是规范行号，除出场表外有内部 `line_id`，可与同版分镜对照。
- `incoming / changes / outgoing`：入场继承、本次有依据的变化、离场状态。同场已确认的别名共享入场和离场快照。人物分别跟踪 `age / look / makeup / hair / injury`，道具跟踪 `holder / condition`；`sender` 是交接前的人物身份 ID。`damaged / restored / consumed` 表示损坏、修复、耗尽；耗尽时清除持有人。
- `pending`：`explicit_alias` 为显式别名提示，`surname_title` 为同姓礼称，`same_name` 为同名，`bilingual` 为至少两次中英文相邻对白，`same_prop` 为同词道具。都有依据行，均不是确认结论。提示有意限制数量，不穷举所有人物、物品组合。
- `scenes`：以标准地点和内外景分组，时段与天气区分 `variant_id`。先查场头，再看明确动作，不从对白推断天气。没有天气证据时为空，未标注地点各自独立。场次序号使用全剧顺序，不是剧本印刷编号。
- `conflicts`：`holder_mismatch` 表示交接前人物与上次持有人 ID 不一致，`self_transfer` 表示转出和接收被认成同一身份，`use_after_consumption` 表示已经耗尽的道具再次出现在非对白描述中。请同时核对 `previous_line` 和 `source_line`，先排除未确认的人物别名或被误认的实物。警告不会修改剧情，也不会阻止生成报告。

### Python 接入与原始位置

```python
from jiang_theatre import ReviewSheet, analyze_continuity
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_json_object

doc = read_document("tests/fixtures/continuity.md")
review = ReviewSheet.model_validate(read_json_object("tests/fixtures/continuity.review.json"))
report = analyze_continuity(doc.text, source_map=doc.mapping, review=review)
for identity in report.identities:
    for obs in identity.observations:
        for fact in obs.changes:
            print(identity.id, fact.field, fact.value, report.locate(fact.source_line))
```

`locate()` 返回原件行、PDF 页、Word 段、表格记录或字幕时间。没有映射时返回规范行。校验已有报告用 `ContinuityReport.model_validate(read_json_object(path))`；要验证内容是否与原文一致，请用相同引擎版本重建比较。

## 4. 实现边界与验收

- [规则](../src/jiang_theatre/continuity/signals.py)只从明确动作或表演括注提取状态。人物需在本稿出场表或说话人中登记；同场同名仍是一个观察，若实际为两人，请先在剧本中用不同称谓区分。不能从任意自然语言自动推演身份、所有权或全部妆造。人名、道具及天气均为有限规则，不替代人工核实。
- 按原文顺序延续各字段最后一次有依据的值，不自动计算年龄、不追踪多处并发伤势、不推算闪回或平行时间线。时间跳跃、同名但不同的地点等仍须人工核对。报告不自动写回项目、分镜或提示词。
- 新增[确认表契约](../schemas/identity-review.schema.json)和[连续性报告契约](../schemas/continuity.schema.json)，均为 1.0。沿用 JSON 上限，长剧需考虑报告的展开体积。确认表和报告包含人物名称及备注，请勿公开私人样本。
- Windows、Python 3.13.14，原 175 项加 133 项新测试，共 **308 项通过**，全工程语句覆盖率 95%。包括[身份及 CLI 集成](../tests/test_continuity.py)、[状态规则](../tests/test_continuity_signals.py)、[空间与别名](../tests/test_continuity_hints.py)。覆盖确认顺序、间接矛盾、拒绝旧表、消耗后复用、两部同名手机、妆造分项、字幕时间错配及项目库只读等场景。

下一步第二部分 E 可消费经核对的身份、状态和场景版本生成资产提示词，并把创作补充与原文依据分开保存。
