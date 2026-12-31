# 匠之剧场 · AB Short Drama Workstation

[![CI](https://github.com/Abramfreemm/Ab-short-drama-workstation/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Abramfreemm/Ab-short-drama-workstation/actions/workflows/ci.yml) · [下载发行包](https://github.com/Abramfreemm/Ab-short-drama-workstation/releases) · [路线图](docs/ROADMAP.md) · [贡献指南](CONTRIBUTING.md) · [MIT](LICENSE)

把中英文短剧剧本转成**可追溯、可修订、可复算**的分镜、时码、灯位与情绪曲线。本地运行，不需要账号、模型密钥或 DSH。

A local-first Python engine for short drama pre-production. Trace shots back to the script, review changes, and export production plans without sending your screenplay to a model.

**当前版本 0.12.0** 在[统一业务服务](docs/SERVICE.md)、[SQLite 本地持久化](docs/DATABASE.md)、[本地回环 HTTP API](docs/LOCAL_API.md)、[只读 MCP 工具](docs/MCP.md)、[Agent Bridge](docs/AGENT_BRIDGE.md)、[独立本地工作台](docs/WORKBENCH_UI.md)和[Agent 提案面板](docs/AGENT_PANEL.md)之上交付 **5H 外部生成适配首切片**：图片、视频、音频适配器彼此独立且默认禁用；只有宿主显式配置、用户逐次授权上传范围和预算后，才提交请求；回执保存在 SQLite，状态不确定时先核对，不自动重试扣费。当前安装仍使用 Python API 与 `jiang` 命令行，不是 Windows 桌面安装程序；制作文档、可选 DSH 插件和真实厂商实付联调仍待完成。

## 快速开始

需要 Python 3.11 或以上版本，建议 3.13。首次安装需要取得依赖；完成安装后，核心流程可离线执行。

```bash
git clone https://github.com/Abramfreemm/Ab-short-drama-workstation.git
cd Ab-short-drama-workstation
python -m venv .venv
```

激活环境：Windows PowerShell 使用 `.\.venv\Scripts\Activate.ps1`；macOS / Linux 使用 `source .venv/bin/activate`。然后在仓库根目录运行：

```bash
python -m pip install .
jiang --help
jiang grade plan tests/fixtures/grading.md --strict -o output/letter.json
jiang grade report output/letter.json -o output/letter.md
jiang grade chart output/letter.json --scene 1 -o output/letter.svg
```

打开生成的 Markdown 报告和 SVG 曲线。示例[《留一盏灯》](tests/fixtures/grading.md)约 22.46 秒，识别出四个情绪峰值，额外强调争执和安慰两处。F 是原文片，不是视频帧。输入与参数相同，结果可以复算。重复运行请用新输出路径，默认不覆盖已有文件。

![《留一盏灯》示例：张力、压迫和亲密三条曲线，以及两处额外强调](docs/letter.svg)

也可以从 [Releases](https://github.com/Abramfreemm/Ab-short-drama-workstation/releases) 下载 Wheel，用 `python -m pip install 路径/文件名.whl` 安装。Wheel 只含程序和许可；要复现全部示例，请下载同版源码包或克隆仓库。详见[发行与验证](docs/RELEASING.md)。

## 从一个镜头开始使用工作台服务

下面用[《最后一封信》](tests/fixtures/acting.md)建一份独立导演本。先把镜头对准林晓，声音仍交给程舟。最后一条命令只预览影响，不改当前版本。请在仓库根目录使用新输出位置。

```bash
jiang production plan tests/fixtures/acting.md --strict -o output/letter-plan.json
jiang workbench init output/letter-plan.json --root output --project letter
jiang workbench shot --root output --project letter --shot 6
jiang director sheet output/letter.director.json --shot 6 --subject listener --name 林晓 --angle 侧面 --reason "先看林晓的反应" -o output/change.json
jiang workbench preview --root output --project letter --sheet output/change.json --markdown -o output/review.json
```

预览会指出 C7–C9 的参考图号也要更新。只有在本机终端核对后才提交，旧确认不能覆盖新版本。见[采用、取消与恢复示例](docs/SERVICE.md)。

## 把已有项目迁入本地 SQLite 工作区

项目档案可以先保存为明确的本地数据库文件；它会保留原稿来源和导演版本链，仍可导出为原来的 JSON。

```bash
jiang project --library output/studio/library.json new "最后一封信" --script tests/fixtures/acting.md
jiang project --library output/studio/library.json list
jiang production plan tests/fixtures/acting.md --strict -o output/studio/letter-plan.json
jiang workbench init output/studio/letter-plan.json --root output/studio --project letter
jiang workspace create output/studio/workspace.sqlite
jiang workspace import output/studio/workspace.sqlite output/studio/library.json
jiang workspace import-book output/studio/workspace.sqlite output/studio/letter.director.json --project <完整项目ID>
jiang workspace verify output/studio/workspace.sqlite
```

已关联项目和导演本的工作区可以用同一套预览规则在数据库内条件提交：

```bash
jiang workspace workbench shot --project-id <项目ID> --book-id <导演本ID> output/studio/workspace.sqlite --shot 6
jiang director sheet output/studio/letter.director.json --shot 6 --subject listener --name 林晓 --angle 侧面 --reason "先看林晓的反应" -o output/studio/first.json
jiang workspace workbench preview --project-id <项目ID> --book-id <导演本ID> output/studio/workspace.sqlite --sheet output/studio/first.json --markdown -o output/studio/sqlite-review.json
jiang workspace workbench apply --project-id <项目ID> --book-id <导演本ID> output/studio/workspace.sqlite --preview output/studio/sqlite-review.json --operation-id first-listener-0001
jiang workspace workbench receipt --project-id <项目ID> --book-id <导演本ID> output/studio/workspace.sqlite --operation-id first-listener-0001
jiang workspace workbench index --project-id <项目ID> --book-id <导演本ID> output/studio/workspace.sqlite
jiang workspace info output/studio/workspace.sqlite
jiang workspace task create --project-id <项目ID> --book-id <导演本ID> output/studio/workspace.sqlite
jiang workspace task run --task-id <任务ID> --media-root <本地媒体目录> output/studio/workspace.sqlite
jiang api serve output/studio/workspace.sqlite --port 8765 --token-file output/studio/api.token
jiang mcp serve output/studio/workspace.sqlite
```

数据库版修订提交、幂等回执、旧工作区迁移与恢复实例隔离见[SQLite 事务提交说明](docs/SQLITE_WORKBENCH.md)；单镜投影的构建、清除、失效规则和测量见[SQLite 单镜投影](docs/READ_VIEWS.md)；离线任务、媒体清单和缺件恢复演练见[SQLite 离线任务](docs/OFFLINE_TASKS.md)；回环 API 的身份、来源、接口和安全边界见[本地回环 API](docs/LOCAL_API.md)；外部 Agent 的 stdio 工具见[MCP 只读工具](docs/MCP.md)。原 5A `workbench` 文件模式保持不变；完整的字段、Python 入口和备份恢复见[SQLite 工作区说明](docs/DATABASE.md)。

## 看一次听者反应镜

用[《最后一封信》](tests/fixtures/acting.md)复现：程舟的一句对白跨四片，C7 只拍林晓听话，声音仍然属于程舟。C8 切回程舟时，系统保留接续关系，不让他重新哽咽。

```bash
jiang acting plan tests/fixtures/acting.md --strict -o output/acting.json
jiang acting report output/acting.json -o output/acting.md
jiang acting trace output/acting.json --shot 7
```

[查看逐片表演、人工调节与黑场反例](docs/ACTING.md)。已有 4B 影调计划时，使用 `acting plan --parent` 沿用实际版本。

## 听者入画时，谁在说话？

沿用上面的表演计划，检查 C7 的说话人、停顿和接句位置。声音单是文字安排，不生成音频。

```bash
jiang sound plan --parent output/acting.json --source tests/fixtures/acting.md --strict -o output/sound.json
jiang sound report output/sound.json -o output/sound.md
jiang sound trace output/sound.json --shot 7
```

[用《站台最后一班车》练习延长停顿和指定重音](docs/SOUND.md)。

## 同一场戏，比较两种画面表达

[《最后一张底片》](tests/fixtures/visual.md)的第 4 镜包含两个原文片，只有前一片带黄铜钥匙的图位。下面将这一个镜头换成二维表达，保留全剧其他镜头的写实设置。

```bash
jiang style plan tests/fixtures/visual.md --preset realism --strict -o output/photo.json
jiang style tune output/photo.json --shot 4 --preset cel --reason "钥匙镜用二维轮廓" --strict -o output/photo-b.json
jiang style diff output/photo.json output/photo-b.json -o output/visual-diff.md
jiang style palette output/photo-b.json -o output/visual-colors.svg
```

[查看九套配色、原稿保护和恢复方法](docs/STYLE.md)。`style` 输出导演单与参考色板，不会重绘素材或改动声画时钟。

## 从剧本到交接

| 想做什么 | 入口 |
|---|---|
| 创建项目、复制、备份和恢复 | [本地项目库](docs/PYTHON_REWRITE.md) · [接入剧本库](docs/SCRIPT_LIBRARY.md) |
| 从文档、字幕和表格追溯到原行 | [18 种扩展名与格式边界](docs/MULTIFORMAT_IMPORT.md) · [候选索引](docs/ASSET_INDEX.md) |
| 区分同名人物、妆造和实物状态 | [跨集连续性](docs/CONTINUITY.md) · [资产卡与修订](docs/ASSET_PACK.md) |
| 拆节拍、核对白、做镜头对照 | [剧情节拍](docs/BEATS.md) · [排时](docs/TIMING.md) · [摄影](docs/CAMERA.md) |
| 画站位图、检查轴线、分组和备料 | [平面调度](docs/BLOCKING.md) · [生产计划](docs/PRODUCTION.md) |
| 局部改镜、锁定、核对影响、恢复 | [导演本](docs/DIRECTOR.md) |
| 按有效机位计算光向，预演反差与冷暖 | [环境照明](docs/ILLUMINATION.md) · [动态影调](docs/GRADING.md) |
| 逐人核对原文动作、听者反应与表演接续 | [表演与微表情](docs/ACTING.md) |
| 核对对白声源、标点停顿、重音和现场声 | [对白与声音导演](docs/SOUND.md) |
| 切换风格、对照色板、恢复局部修改 | [视觉风格与导演表达](docs/STYLE.md) |
| 在本机预览、确认并提交当前项目的变更 | [统一业务服务](docs/SERVICE.md) |
| 建立 SQLite 工作区，导入、导出、核验和备份 | [本地 SQLite 工作区](docs/DATABASE.md) |
| 在 SQLite 工作区预览、确认提交并按操作编号恢复回执 | [SQLite 事务提交](docs/SQLITE_WORKBENCH.md) |
| 构建、清除可重建的单镜投影并观察体积与延迟 | [SQLite 单镜投影](docs/READ_VIEWS.md) |
| 创建、执行、取消和重试离线媒体校验任务并诊断缺件 | [SQLite 离线任务](docs/OFFLINE_TASKS.md) |
| 启动仅回环的本地 HTTP API，按令牌和来源授权查询、预览与提交 | [本地回环 API](docs/LOCAL_API.md) |
| 通过 stdio 向外部 Agent 发现并调用只读 MCP 工具 | [MCP 只读工具](docs/MCP.md) |
| 用受控 MCP stdio 桥接器探测、调用只读工具并处理超时/取消 | [Agent Bridge](docs/AGENT_BRIDGE.md) |
| 在回环网页中读取项目、预览单镜修订并经本机确认提交 | [独立工作台](docs/WORKBENCH_UI.md) |
| 选择单镜上下文，接收受控 Agent 提案并审阅或拒绝 | [Agent 提案面板](docs/AGENT_PANEL.md) |
| 显式授权外部图片、视频、音频生成 | [外部生成适配](docs/EXTERNAL_GENERATION.md) |

`--strict` 检查相应计划的逻辑阻断，并不证明图片和声音已就绪。程序不会自动上传剧本、提交付费任务或渲染成片。规则建议不替代导演判断，扫描件 OCR 不在本版范围内。

## Python API

```python
from jiang_theatre import build_grade_plan, grade_group_payload

plan = build_grade_plan("内 客厅 夜\n甲（怒吼）：你给我滚出去！", strict=True)
print(plan.total_ms, plan.frame(1).end.tension)
handoff = grade_group_payload(plan, 1)
```

已有排时、修订和布光时，应传入对应的父计划，而不是从原稿重新推算。见[核心架构](docs/ARCHITECTURE.md)、[数据契约](docs/CONTRACTS.md)、[JSON Schema](schemas/)和[迁移指南](docs/MIGRATION.md)。

## 参与开发

- 开发安装：`python -m pip install -e ".[dev]"`。最短回归命令：`python -m pytest`。
- [贡献指南](CONTRIBUTING.md) · [更新记录](CHANGELOG.md) · [报告安全问题](SECURITY.md)。请勿提交真实项目库、剧本文本、媒体或密钥。计划和报告可能含完整原文。
- [MIT 许可证](LICENSE)。许可覆盖仓库提供的代码和文档，不授予任何第三方剧本、模型、平台或素材的权利。
