# 第二部分 · 可追溯解析与资产候选索引

**开发版本 0.1.1｜2026-12-25｜本次完成文本解析纠错与资产索引，不是完整资产生产系统。**

> 本文是 0.1.1 的历史验收记录。0.2.0 现已支持[多格式导入及来源追溯](MULTIFORMAT_IMPORT.md)。对含来源映射的文档，重建资产时须传 `extract_assets(doc.text, source_map=doc.mapping)`。

## 使用方法

在「匠之剧场」根目录运行以下 PowerShell 命令。读取的是本地示例，不需要账号、密钥或远程模型。

```powershell
$py = '.\.venv\Scripts\python.exe'
$run = 'output/asset-demo-' + [guid]::NewGuid().ToString('N')
& $py -m jiang_theatre assets tests/fixtures/rain_night.txt -o "$run/assets.json"
& $py -m jiang_theatre build tests/fixtures/rain_night.txt -o "$run/result.json"
& $py -m jiang_theatre validate "$run/result.json"
```

已有项目库也可以作为输入，无须把剧本复制出来：

```powershell
& $py -m jiang_theatre project --library "$run/library.json" new '雨夜' --script tests/fixtures/rain_night.txt
& $py -m jiang_theatre assets --library "$run/library.json" -o "$run/from-library.json"
(Get-FileHash "$run/assets.json").Hash -eq (Get-FileHash "$run/from-library.json").Hash
```

省略 `--id` 使用当前项目，传入 `--id <完整项目ID>` 可指定其他项目。命令不切换项目、不修改库、不覆盖已有输出。`validate` 用于分镜结果；资产索引使用下面的 Python 契约校验。

```python
from jiang_theatre import AssetIndex, extract_assets
from jiang_theatre.security import read_json_object, read_script


def check_index(index_path: str, script_path: str) -> bool:
    saved = AssetIndex.model_validate(read_json_object(index_path))
    return saved == extract_assets(read_script(script_path))
```

校验分两步：先拒绝不符合契约的数据，再按相同引擎版本从原文重建比较。前一步只能证明结构和部分引用一致，不能证明道具真的写在该行。

## 怎样从候选追到镜头

[雨夜样本](../tests/fixtures/rain_night.txt)解析出 **4 个人物、3 个场次、4 个道具候选**。同一个词可以来自不同证据类型：

| 道具候选 | 原文行号 | 依据 |
|---|---|---|
| 离婚协议 | 3 | 动作 `action` |
| 手机 | 14 | 动作 `action` |
| 眼镜 | 17、21 | 说话人括号中的指示 `direction` |
| DNA报告 | 18、19 | 第 18 行为台词 `dialogue`，第 19 行为动作 `action` |

例如，不能因为第 18 行说到了 DNA 报告，就认定该镜头中必须出现报告。应当先核对第 19 行的动作，再决定在哪个镜头展示。

1. 确认索引和分镜结果使用相同的 `source_sha256` 和 `engine_version`。摘要对应规范化后的 UTF-8 文本，不是原文件字节。
2. `episode` 是集号，`scene` 是解析器按全文顺序生成的场次序号；不是剧本中每集重置的场号。`source_line` 从 1 开始，空行也计数。
3. 以 `line_id` 对照 `result.parse.scenes[].lines[]`，再查 `result.storyboard.segments[].shots[].line_ids`。长台词可能对应多个镜头。不能把 `line_id` 当成原文行号。
4. 人物来源分 `speaker`（说话人）和 `cast`（出场表）。出场表本身不是正文镜头，保留物理行号，不伪造 `line_id`。场次以场头或隐式首行定位，按次保留，不按地点合并。

## 本轮修正及边界

- 原有小传及英文 V.O. 测试已通过。新增混排样本先复现了 6 个失败用例，修正后原样通过。`CARLOS` 不再丢失 `OS`，`nervous` 不再因包含 `vo` 被当成画外音，`外婆` 不再误开新场。支持 `1-1：傍晚 外 站台`，傍晚归入黄昏。
- [资料区样本](../tests/fixtures/metadata.txt)中的第一集定位到第 9 行，人物首次明确出场定位到第 11 行，而不是资料区第一行或场头。首次来源是出场表或首句对白，不是自然语言里第一次提到姓名。
- [混排样本](../tests/fixtures/traceability.md)输出 6 人、2 场、2 个道具候选。人物小传的怀表、预告中的戒指不进入正文索引。若小传和正文都是“姓名：内容”且没有明确分隔，仍可能存在歧义，建议加“正文”或集场标头。
- 道具采用有限的中英词表、同起点长词优先，同一行同一来源去重。按词汇聚合不代表是同一件实物；不判断所有权、否定句或重要性。未做同义词归并、动作中无台词人物识别、定妆提示词或图片生成。
- [纯文本边界](../src/jiang_theatre/text.py)不依赖文件系统。CLI 和项目库处理路径与文件，核心不加载存储层。`build` 的结果和项目库仍是 1.0 结构；[资产索引](../schemas/asset-index.schema.json)单独使用 `jiang-theatre-assets` 1.0。旧结果不会自动重写。

## 验收与后续

Windows / Python 3.13.14：原 53 项 + 25 项新增测试，78 项通过。全工程语句覆盖率 96%，资产模块 100%。已核对直接输入与项目库输入逐字节一致，以及原有 3 份 TXT 批处理样本。测试入口：[解析及来源行](../tests/test_traceability.py)、[资产及契约](../tests/test_assets.py)。覆盖率不代表能识别所有剧本格式。

```powershell
& $py -m pytest --cov=jiang_theatre --cov-report=term-missing
& $py -m ruff check .
& $py -m ruff format --check .
& $py -m mypy
& $py -m bandit -c pyproject.toml -r src
& $py -m build
```

本篇记录资产索引初版。后续实现见[多格式与来源映射](MULTIFORMAT_IMPORT.md)及[别名与身份确认](CONTINUITY.md)。开源基线的授权范围见[许可证](../LICENSE)。
