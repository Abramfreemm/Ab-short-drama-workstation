# 第二部分 C：多格式剧本导入与来源追溯

**匠之剧场 0.2.0 · 2026-12-25**

同一句“Keep the key.”在字幕中跨两行，在 Word 中是一个段落，在 PDF 中是第一页第二行。导入器先把不同格式转成相同的剧本行，再把每一行的原始位置单独存起来。生成分镜时沿用现有 `line_id`，不把字幕时间当作镜头时间，也不把文档页码当成集号。

## 1. 用随包样本试一次

在工程根目录、已安装本工程的 Python 3.11+ 环境运行。旧环境需要更新依赖，可先执行 `python -m pip install -e ".[dev]"`。下例使用 PowerShell，每次生成独立输出目录。

```powershell
$py = '.\.venv\Scripts\python.exe'
$run = 'output/import-' + [guid]::NewGuid().ToString('N')
$src = 'tests/fixtures/imports/station.srt'
& $py -m jiang_theatre ingest $src -o "$run/doc.json"
& $py -m jiang_theatre build "$run/doc.json" -o "$run/result.json"
& $py -m jiang_theatre validate "$run/result.json"
& $py -m jiang_theatre trace "$run/result.json" --shot 1 --source $src
& $py -m jiang_theatre assets $src -o "$run/assets.json"
```

`ingest` 是可选中间步骤。若不需要检查规范文本，直接用 `build $src` 即可。`trace` 每个命中的规范行打印一个 JSON 对象，第一条为：

```json
{"source_line":2,"format":"srt","start":7,"end":8,"cue":2,"start_ms":1200,"end_ms":3000}
```

含义：规范正文第 2 行来自原字幕第 7–8 行、第 2 个字幕块，播放位置 00:01.200–00:03.000。第 1 镜还关联另一条台词，因此会再打印一条记录。`--line 2` 可以替代 `--shot 1`，只查这条规范行。`--source` 可选；建议交付前传入原件复核。仅改字幕时间而正文不变，也会被识别为不同来源。

## 2. 支持范围和坐标

所有位置从 1 开始，`start`、`end` 均包含端点，时间以整数毫秒计。`source_line` 总是**规范文本行号**。`line_id` 是解析器分配的动作和对白内部编号，不能用作原文件位置。

| 扩展名 | 解析方式 | 来源定位和限制 |
|---|---|---|
| TXT、MD、MARKDOWN | 规范换行，保留空行和 Markdown 文本，不渲染 HTML | 原文件物理行号 |
| SRT、VTT | 识别时间、编号、样式、VTT 说话人；合并视觉折行，显式说话人可拆成多行 | 正文物理行范围、`cue`、`start_ms/end_ms`；cue 是时间块顺序号，不是文件中的自定义编号 |
| ASS、SSA | 从 Events 的 Dialogue 取台词，按 Format 映射，保留正文逗号，处理样式和换行 | Dialogue 物理行、时间和序号。注释、纯绘图不作为正文 |
| CSV、TSV | 严格表头、引号、跨行单元格；重复集场标头去重 | 物理起止行和记录序号 `record`，表头算第 1 条；一条记录可产生集、场、动作、对白多个规范行 |
| Fountain | 角色行、括注、多行对白、强制动作、场头、注释与标题页 | 角色到对白末尾的物理行范围；不是完整排版渲染器 |
| FDX | 只取 Final Draft 正文 Content，合并角色、括注及对白，忽略标题页 | 正文 Paragraph 顺序号范围，双人对白按正文顺序展开 |
| DOCX、DOCM、DOTX | 只读 Word 主文档段落和表格；不运行宏，不读页眉页脚 | 表外段落按顺序计数，含空段；表内为表序号 `table` 和行号 `record`。不推断 Word 页码；嵌套表格请先展开 |
| DOC | 有限支持 Word 97–2003 OLE 主文档和分段表，Unicode 或西文压缩片段 | 解码后正文逻辑行；加密、旧版、特殊代码页、复杂字段建议另存 DOCX |
| RTF | 读取段落、Unicode 转义和代码页 | 解码后的逻辑文本行，不是 RTF 控制字所在物理行 |
| PDF | 逐页读取可选取的文本层 | `page` 是原 PDF 页序号，`start/end` 是该页提取文本行，不是视觉坐标。无文本页记录警告，不前移后续页码；整份无文字则报错。无 OCR，多栏、断行和阅读顺序需人工复核 |
| JSON | 字符串、`script` 包装、行数组、`lines` 或 `dialogues`，或已生成的规范文档 | 字符串按其内部物理行；数组按元素顺序号，不是 JSON 排版行。项目备份、资产及分镜结果不得当成剧本 |

字幕未署名的普通句子按对白计时，`speaker` 为空，不自动创建角色。明确的括号动作、音效和音乐标记保留为动作。字幕不自动按时间重新排序，字幕区间只供来源追溯，不改变原有节奏拟合策略。表格或 FDX 中的显式说话人最终仍受现有解析器的姓名和括注规则约束。

### 表格与 JSON 的最小输入

CSV 或 TSV 建议从以下列开始。可以使用中英文别名，未识别、歧义和重复的列会拒绝，不会默默丢弃。序号只接受数字。无需角色的原始剧本行可放 `文本` 列。若使用 `台词` 列，请同时提供角色。

```csv
集号,场景,角色,台词
1,内 办公室 日,阿宁,手机在吗？
1,内 办公室 日,小陈,在这里。
```

```json
{"lines":["第1集","内 办公室 日",{"角色":"阿宁","台词":"手机在吗？"},{"speaker":"小陈","text":"在这里。"}]}
```

JSON 行对象只允许一个正文键及最多一个说话人键；一条数组记录是一行，不允许嵌入另一个多行剧本。整篇文本请用 `{"script":"第1集\n小林：你好。"}`。不要用 `project import` 导入普通剧本，该命令只用于备份。

## 3. 项目库、批处理与 Python

```powershell
& $py -m jiang_theatre project --library "$run/library.json" new '站台' --script $src
& $py -m jiang_theatre project --library "$run/library.json" build -o "$run/project.json"
& $py -m jiang_theatre trace "$run/project.json" --line 2
& $py -m jiang_theatre batch tests/fixtures/imports "$run/batch" --all-formats
```

修改备注、复制、导出与恢复保留映射；`project edit --script` 重新导入并替换旧坐标。直接使用 Python 将 `script` 改成字符串会清空原有映射，避免旧坐标指向新正文。默认 `batch` 仍筛选 `*.txt`；`--pattern` 与 `--all-formats` 二选一。批量目录要与输出根目录分开，单个失败不阻断其他文件，部分失败返回码为 1，参数或单文件错误为 2。默认不覆盖输出。

```python
from jiang_theatre import extract_assets, generate
from jiang_theatre.importers import read_document
from jiang_theatre.security import result_envelope

doc = read_document("tests/fixtures/imports/station.pdf")
result = generate(doc.text, source_map=doc.mapping)
output = result_envelope(result, doc.mapping)
print(output.trace_shot(1))
assets = extract_assets(doc.text, source_map=doc.mapping)
ref = assets.props[0].references[0]
print(doc.source_map.locate(ref.source_line))
```

从旧 `read_script()` 调用仍能得到纯字符串，但它不携带映射。需要保留未署名字幕语义或原始位置时请改用 `read_document()`，如上例把映射传入 `generate` 和 `extract_assets`。

## 4. 契约、版本和边界

- [ScriptDocument 1.0](../schemas/script-document.schema.json) 保存规范文本与 `source_map`。`origins[n-1]` 对应第 n 行，原件摘要 `raw_sha256` 与正文摘要 `source_sha256` 分开记录，不保存绝对路径。原件不内嵌，请自行留存。
- 分镜结果、资产索引、项目库含来源映射时使用版本 1.1。已有 1.0 继续读取，普通 UTF-8 无 BOM 的 TXT/MD/MARKDOWN 直接沿用物理行号，不在这些产物里重复保存逐行映射；需要字节摘要时保留 `ingest` 文档。旧版程序不能读取 1.1。
- `trace` 默认读取已经校验过的结果坐标。`--source` 对 1.1 重新核对完整映射、原件及正文摘要；无映射的 1.0 仅能核对原始规范正文，不能还原过去丢失的格式信息。校验不等价于签名认证。
- 默认 `auto` 为 UTF-8 或 BOM 指示的 UTF-8/UTF-16，其他文本显式使用 `--encoding gb18030`、`big5`、`utf-16le`、`utf-16be`。不确定编码时不做有损猜测。二进制文件和 RTF 使用自动模式；混合旧编码语料请分批运行。
- TXT/MD/MARKDOWN 原文件最多 2 MiB，其他非 JSON 格式最多 16 MiB，JSON 最多 32 MiB。规范文本最多 2 MiB、50,000 行，单条正文仍受解析模型限制。Word 主 XML 最大 12 MiB，压缩包最多 2,048 项；PDF 最多 500 页。JSON 另外受 64 层、30 万节点限制，较长映射可能先触及该限制。建议大型合集按集拆分。
- 接收来源不明的文档时先在隔离环境复核。XML 禁用 DTD 和外部实体，文档解析不上传文件；格式读取器不是系统级沙箱。导出物含明文，不要提交私人剧本或项目库。

## 5. 验收记录

Windows / Python 3.13.14。测试从 78 项增至 **175 项，全部通过**，全工程语句覆盖率 94%。Ruff、格式检查、mypy 和 Bandit 通过。两个 XML 模块仅在 `TYPE_CHECKING` 下引用标准库元素类型，对该类型导入做了定点 B405 说明；运行时由 defusedxml 解码。

[跨格式测试](../tests/test_documents.py)以同一场景和两句英文对白对照 18 个扩展名，要求规范正文、解析对象和分镜对象一致，单独比较各自坐标。DOCX 与两页 PDF 使用生成并回读的文件；旧 DOC 是合成 OLE 分段样本，DOCM/DOTX 验证共享 OOXML 正文读取路径，并非真实含宏文档或所有 Word 模板兼容性验证。测试还覆盖了改字幕时间、空白 PDF 页、跨行单元格、错位映射、未知字段和项目复制恢复。

| 同一条对白 | 实测来源 |
|---|---|
| [SRT](../tests/fixtures/imports/station.srt) | 第 7–8 行，第 2 条，1200–3000 ms |
| [CSV](../tests/fixtures/imports/station.csv) | 第 2–3 行，记录 2 |
| [Fountain](../tests/fixtures/imports/station.fountain) | 第 5–6 行 |
| [FDX](../tests/fixtures/imports/station.fdx) | 正文段落 2–3 |
| [DOCX](../tests/fixtures/imports/station.docx) | 表外段落 2 |
| [PDF](../tests/fixtures/imports/station.pdf) | 第 1 页第 2 行；下一句在第 2 页第 1 行 |

复查：`python -m pytest`。专项入口：[字幕](../tests/test_import_subtitles.py)、[专业剧本及表格](../tests/test_import_screenplay.py)、[端到端与异常文档](../tests/test_documents.py)。下一阶段可利用这些来源坐标做人物别名与资产身份的人工核对；当前不自动合并同名角色或跨集实物。
