# 第二部分 E：资产卡、提示词修订与镜头引用

**软件包 0.4.0 · 解析及连续性引擎 0.3.0 · 2026-12-26**

用同一份剧本和已确认的身份关系，生成可复用的人物、妆造、场景和道具参考卡。每张卡分别保存原文依据、规则归纳、人工设计、自动生成稿及最终提示词，最后把卡片 ID 对应到分镜。全程离线，只生成文本和 JSON，不上传剧本、不生成图片或视频。

## 一、用三集《站台》复现

在工程根目录使用 PowerShell。新环境先按照 [README](../README.md#快速开始) 安装。以下命令每次写入新目录，保留历史文件。

```powershell
$py = '.\.venv\Scripts\python.exe'
$run = 'output/pack-' + [guid]::NewGuid().ToString('N')
$src = 'tests/fixtures/continuity.md'
$review = 'tests/fixtures/continuity.review.json'
& $py -m jiang_theatre build $src -o "$run/board.json"
& $py -m jiang_theatre pack build $src --review $review --strict -o "$run/v1.json"
& $py -m jiang_theatre pack template "$run/v1.json" -o "$run/my-edits.json"
& $py -m jiang_theatre pack build $src --previous "$run/v1.json" --edits tests/fixtures/pack.edits.json --strict -o "$run/v2.json"
& $py -m jiang_theatre pack check "$run/v2.json" --result "$run/board.json"
& $py -m jiang_theatre pack diff "$run/v1.json" "$run/v2.json" -o "$run/diff.json"
& $py -m jiang_theatre pack export "$run/v2.json" -o "$run/prompts.md"
```

[剧本](../tests/fixtures/continuity.md)、[身份决定](../tests/fixtures/continuity.review.json)、[示例美术修订](../tests/fixtures/pack.edits.json)均随源码包提供。第 4 条命令使用示例美术修订；若已编辑自己的 `my-edits.json`，请用它替换示例修订路径。

| 样例结果 | 如何核对 |
|---|---|
| 4 张人物身份卡 | 林晚、林小姐、林总按示例决定共用一人；两位轮班保安独立，另有周衍。 |
| 2 张妆造卡 | 第 4 行白衬衫、左手受伤；第 16 行换黑色风衣，伤势仍引用第 4 行。 |
| 2 张场景卡 | 第 1、3 集复用日晴站台，第 2 集使用夜雨站台。 |
| 2 张道具卡 | 第 5、11 行手机共用未说明损坏的版本，第 17 行使用损坏版。第 12 行对白提及不额外建卡。 |
| 6 个镜头 | 第 6 镜引用日晴站台、周衍、损坏版手机、林晚和黑色风衣妆造。 |

示例修订直接修改 6 张卡，人物设计同时传给两张妆造卡，因此对照结果为 **8 张卡变化，0 个镜头引用变化**。林晚眉尾的痣、两位保安不同的脸型和手机背壳的掉漆均是样例美术设计，并非剧本陈述。原文证据与镜头引用未被更改。

## 二、处理自己的剧本

先用 [continuity](CONTINUITY.md) 核对人物和实物。`--review` 接收身份确认表，`--continuity` 接收完整连续性报告，二选一；报告会从原稿重新计算比对。两项都不提供时不主动合并身份。`--strict` 在仍有待审身份或连续性冲突时拒绝生成；普通提示、缺失描述和刻意跳过的对白道具仍须人工查看。

```powershell
& $py -m jiang_theatre pack build '我的剧本.docx' --continuity '核对报告.json' --strict -o "$run/mine.json"
& $py -m jiang_theatre pack template "$run/mine.json" -o "$run/edits.json"
# 编辑并保存 edits.json，再执行：
& $py -m jiang_theatre pack build '我的剧本.docx' --previous "$run/mine.json" --edits "$run/edits.json" -o "$run/revised.json"
```

也可用 `--library 项目库路径 [--id 完整项目ID]` 替代剧本路径。省略 ID 使用当前项目，只读，不切换项目。命令行显式参数优先，其次为项目参数、上一版参数、引擎默认值。`--style` 支持 `都市电影感`、`urban_cine`、`hk_retro`、`guofeng_dark`、`cel_comic` 或自定义文字。分镜参数与普通 `build` 对齐。更换风格或节奏后，用相同参数重建配套分镜结果再执行 `pack check --result`。

## 三、修订与锁定

`pack template` 导出基于当前版本的 JSON 表。保留 `kind`、`schema_version`、`base_digest`；`edits` 可只保留要修改的项。下面是一项，不是整份文件：

```json
{"card_id":"character.c1.1","name":"林晚","design":"左眉尾有一颗浅褐色小痣，眉峰平缓","locked":true}
```

| 字段 | 效果 |
|---|---|
| `card_id`、`name` | ID 定位资产，名称仅供核对。不能借修订改身份、来源、时段或绑定。 |
| `design` | 人工创作补充，最多 700 字符；加入两条正向生成稿。人物卡的设计传给未锁定妆造，不把三视图整段提示词传过去。 |
| `tags`、`natural`、`negative` | 分别完整覆盖标签式、自然语言式和负向词，单项最多 8,000 字符；不会改变其他轨道。人工覆盖优先于自动组装，手改一轨后应检查另一轨是否也需要更新。 |
| `locked` | 设为 `true` 后保留整卡，包括原风格和继承设计。后续如需修改，显式设为 `false`；仅删除锁定字段不会解锁。 |
| `clear` | 如 `["natural"]` 表示清除人工覆盖并恢复当前生成稿。先从该项删除 `natural`，不可一边清除一边设置同一字段。可用字段还有 `tags`、`negative`、`design`。 |

省略或填 `null` 不清除已有值。空白文本、重复卡 ID、未知卡名或字段、冲突操作、过期修订表都不能写入新包。版本变化后重新导出模板。未做任何修改的重建不会增加版本。更改原文、来源映射或身份决定需重新建包，不能把旧版修订硬套到新身份上。锁定保护由正常修订流程实现，不是文件权限或数字签名。

`pack diff` 在相同身份决定和来源下列出变化的卡片字段、最终提示词每轨的修改前后内容、分镜引用变化和参数变化。`previous_digest` 关联上版；历史文件由调用方保留，不会自动覆盖或从摘要恢复原稿。

## 四、证据与分镜引用

- `traits` 的 `literal` 表示能在给定规范行定位的词组，`rule` 是归一化结果，如把“摔碎”记录成 `damaged`。`manual` 是人工设计或覆盖；`inherited_design` 是妆造卡当时沿用的身份设定。`generated` 是结合可用证据与人工设计的自动稿，`prompts` 是最终采用稿。风格、摄影和构图要求属于生成建议，不是原文事实。
- 稳定面部特征在人物身份卡，年龄、服装、发型、妆容和伤势按状态组合建妆造版本；同场换装只从发生变化的行开始生效。无明确妆造时仅建身份卡，不假设年龄、性别、国籍或服装。相互矛盾的描述留在证据中并提示复核，不自行选择。
- 同空间不同天气的场景卡可复用明确的固定布局与陈设；同一实物的不同状态可复用稳定外形。耗尽当行沿用动作前版本，后续仍处于耗尽状态的提及不会生成新的可用实物。
- `shots` 记录集、场、镜头、正文 ID 和候选卡 ID。仅有出场表或画外音不足以把人物绑定到画面，纯对白提及和部分否定、假设动作不自动绑定道具。引用按正文行匹配，是给第三部分使用的候选清单，不代表已判断每个物件一定入画。一个镜头包含多行时可能关联多个状态，具体切点还需复核。
- `pack check` 校验结构、版本和关联；加 `--result` 对照分镜摘要、参数、逐镜行号和来源映射。它不从文件内容证明美术描述真实；原文核对请使用相同来源与确认表重建。Markdown 是阅读副本，不能代替 JSON 作为修订基版。

## 五、Python 调用

```python
from jiang_theatre import ReviewSheet, build_asset_pack
from jiang_theatre.importers import read_document
from jiang_theatre.security import read_json_object

doc = read_document("tests/fixtures/continuity.md")
review = ReviewSheet.model_validate(read_json_object("tests/fixtures/continuity.review.json"))
pack = build_asset_pack(doc.text, source_map=doc.mapping, review=review, strict=True)
for card in pack.for_shot(6):
    print(card.id, card.prompts.natural)
    for trait in card.traits:
        print(trait.basis, trait.value, pack.locate(trait.source_line))
```

## 六、边界与验收

这是规则系统而非完整语义识别。人物、道具及陈设的字面细节主要识别常见中文动作和括注，超过 512 字符或引号不成对时跳过这部分细节提炼。标签式以英文为主，未收录的专名、属性及人工中文补充按原词保留。资产包、修订表和对照文件包含明文，请妥善保存。导出沿用 JSON 大小及节点限制，超大项目建议分批规划。

本地 Windows / Python 3.13.14：原 308 项测试，新加 86 项，合计 **394 项通过**，全工程语句覆盖率 95%。测试入口：[端到端修订和镜头引用](../tests/test_asset_pack.py)、[细节规则](../tests/test_pack_details.py)、[双轨提示词](../tests/test_pack_prompts.py)。

软件包版本与引擎版本分开：本次只增加资产生产和导出能力，未改动 0.3.0 的解析、分镜与身份确认逻辑。三种新文件的公开契约分别为[资产包](../schemas/asset-pack.schema.json)、[修订表](../schemas/card-edits.schema.json)、[对照结果](../schemas/pack-diff.schema.json)，版本均为 1.0。
