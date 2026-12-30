# 数据契约与版本迁移

## 一句话理解

数据契约就是：**模块交接数据时，双方先约定“有哪些字段、是什么类型、什么范围合法、缺失或多出字段怎么办”，并用代码自动检查。**

它不是只写在 Wiki 里的约定。`models.py` 使用 Pydantic 将约定变成运行时边界，JSON Schema 则让其他语言也能遵守同一份协议。

## 示例

一个镜头不能只是这样的任意字典：

```json
{"start": "一会儿", "duration": -3, "speaker": 42}
```

它必须符合 `Shot`：开始时间非负、结束时间大于开始时间、时长为正、源行 ID 为正整数，而且结束减开始必须等于时长。错误会在进入后续模块前被发现。

## 三层检查

1. **字段检查**：必填、类型、最大值、最小值、枚举、正则。
2. **跨字段检查**：例如 `end - start == duration`。
3. **跨对象检查**：例如分段中的所有镜头必须覆盖该段源行；安全边界拒绝敏感字段与未知字段。

## 0.6.2 SQLite 事务提交（不新增公开 JSON 契约）

`SqliteWorkbench` 复用 0.6.0 的 `ShotView`、`ChangePreview` 与 `CommitReceipt`，新应用层不改变其结构。数据库结构升至 v2，新增 `operation_receipts` 与 `schema_migrations` 的版本 2 记录；它不是新的 JSON 导出格式。操作编号、工作区实例与请求摘要由应用层校验，回执内容必须与修订记录和历史版本链一致，迁移前备份仍保留旧结构版本供 `restore` 升级。迁移校验值与业务历史摘要是不同概念。

## 0.6.3 SQLite 单镜投影（不新增公开 JSON 契约）

`shot_projections` 保存的仍是原 [ShotView 1.0](../schemas/workbench-shot.schema.json) JSON，但它是可按当前导演版本重建的派生缓存，不是新的导出契约，也不能作为修订或审批依据。索引键包含导演本、版本头、规则版本、投影版本与镜号；`verify` 核对投影内容与当前导演版本链的对应关系。构建或清除投影不会修改 `ShotView` 结构。数据库结构升至 v3，新增 `schema_migrations` 的版本 3 记录。见[SQLite 单镜投影](READ_VIEWS.md)。

## 0.6.4 SQLite 离线任务（不新增公开 JSON 契约）

`workspace_tasks` 与 `task_attempts` 是应用内部任务账本，不是新的项目或媒体 JSON 导出格式。任务结果 JSON（`kind: jiang-theatre-media-check`）由应用输出并保存在尝试记录中；它复用 3E `MediaManifest` 与导演版本的既有契约，不包含媒体字节或本机绝对路径。数据库结构升至 v4；`verify` 核对任务输入摘要、尝试连续性、租约状态和结果摘要。见[SQLite 离线任务](OFFLINE_TASKS.md)。

## 0.7.0 本地回环 API（不新增公开 JSON 契约）

`/v1` 请求/响应复用既有 `ShotView`、`DirectorSheet`、`ChangePreview`、`CommitReceipt` 与任务账本字段，不新设领域 JSON Schema。HTTP 层只增加路径、状态码和统一错误对象；令牌与来源校验属于本地 API 适配器，API 不接受工作区路径、SQL、媒体根或模型批准。见[本地回环 API](LOCAL_API.md)。

## 0.8.0 只读 MCP 工具（不新增公开 JSON 契约）

`jiang mcp serve` 的 MCP `tools/list` 输入 Schema 从现有 `DirectorSheet` 等 Pydantic 模型生成，工具结果复用 `ShotView` 与 `ChangePreview` 的 1.0 字段；不新增项目/导演本导出格式。MCP 服务器只读映射四个工具，不暴露 apply、SQL、文件或 shell。协议版本、标准输入输出与工具调用信封属于 MCP 适配器，不属于领域 JSON 契约。见[只读 MCP 工具](MCP.md)。

## 0.11.0 Agent 提案面板（不新增公开 JSON 契约）

`agent-proposals` 的上下文、状态和提案是 5G 本机适配器在单镜与现有 `DirectorSheet` / `ChangePreview` 契约上生成的临时视图；不是新的项目或导演本 JSON Schema。提案不能携带批准凭证，确认和写入继续复用既有工作台契约。见[Agent 提案面板](AGENT_PANEL.md)。

## 0.10.0 独立工作台（不新增公开 JSON 契约）

`workbench_ui/` 通过 `/v1/projects/{project_id}`、`.../history` 与 `.../export` 读取现有 `Project`、历史摘要和 `DirectorBook` JSON；预览/确认继续复用 `DirectorSheet`、`ChangePreview` 和 `CommitReceipt` 1.0 契约。新增网页会话、静态文件路由与一次性确认是适配器控制面，不是新的领域 Schema。见[独立本地工作台](WORKBENCH_UI.md)。

## 0.9.0 Agent Bridge（不新增公开 JSON 契约）

Agent Bridge 的 `probe`/`describe` 结果和 `BridgeDescriptor`/`BridgeResult` 是本地桥接适配器的运行时状态，不新增项目或导演本 JSON Schema；调用输入与结果继续复用 MCP 1.0 工具契约。状态枚举 `ok/unsupported/error/timeout/cancelled/closed` 只用于桥接控制与降级，不是用户批准或正式版本状态。见[Agent Bridge](AGENT_BRIDGE.md)。

## 0.6.1 本地工作区（不新增公开 JSON 契约）

[SQLite 工作区](DATABASE.md)有独立的数据库结构版本（当前 `PRAGMA user_version = 3` 和应用标识 `JTDB`），不是新的 JSON 导出格式。项目输入与导演本仍分别使用原 [项目库](MIGRATION.md) 与 [导演本](../schemas/director-book.schema.json) 1.0 契约；导出时从数据库重新构造对象并完整校验。数据库迁移摘要与业务历史摘要是不同概念，不能用 Schema 校验代替版本重放。

## 0.6.0 工作台单镜与确认提交

[单镜视图](../schemas/workbench-shot.schema.json)只返回本镜片段和引用，图号和音号仍以组为单位。`moments` 保留逐片时间、声道和机位；`images` 和 `audios` 的 `frames` 只标出本镜实际使用相应素材的原文片，不带组内其他镜头的引用原因、清单索引或磁盘路径。预览输入沿用 3F [导演修订表](../schemas/director-edits.schema.json)，应用层只接收单目标子集。[工作台预览](../schemas/workbench-preview.schema.json)包含项目代号、作用域摘要、3F 预览和逐镜前后对照。`review_id` 覆盖整个预览（排除自身），没有授权效力。`record.head` 是采用后预期的导演版本摘要。

[提交回执](../schemas/workbench-receipt.schema.json)记录项目、前后摘要、实际版号、范围和恢复来源，不复制剧本。`head` 必须等于采用的 `record.head`。正式状态只有原 3F 导演本；确认是本机受信入口，不从 JSON 接收。以上三份契约都是 1.0 版。见[应用服务](SERVICE.md)。

## 0.5.4 视觉风格与导演表达

[StyleProfile 1.0](../schemas/style-profile.schema.json) 是不含剧本和文件路径的风格快照。[StyleOptions 1.0](../schemas/style-options.schema.json) 组合全剧偏好和局部请求，局部项绑定 `expected_context = sound.context_digest`。[StylePlan 1.0](../schemas/style-plan.schema.json) 包含完整 `sound`、追加式 `history` 和生效 `track`。`evidence` 从 1 起引用 `track.cues`；图号按组，镜号按全剧。有效建议由 `note.profile_id` 关联实际采用的快照；黑场和锁镜只保存保护原因。读取时验证版本链并重放生效结果。`jiang-theatre-style-trace` 和 `jiang-theatre-style-group` 是局部视图，不能当作计划回读。见[风格说明](STYLE.md)。

## 0.5.3 对白与声音

[SoundPlan 1.0](../schemas/sound-plan.schema.json) 嵌入 `acting`、原稿声源标记 `marks`、[SoundOptions 1.0](../schemas/sound-options.schema.json) 和 `track`。`channel`、`speaker`、`speaker_id`、`audio_number` 沿用有效生产片；`route` 是声源细类。`window` 用整数毫秒记录起手、标点、净发声、行尾和其他时间，合计必须等于片长。`continued_from` 只指同一对白行紧邻的前片，不指前一个画面人物。局部调节绑定 `input_digest`（表演版本和所用原稿标记），重音使用整行正文字符区间。`jiang-theatre-sound-trace`、`jiang-theatre-sound-group` 是交接视图，不能回读替代计划。见[声音说明](SOUND.md)。

## 0.5.2 人物表演

[ActingPlan 1.0](../schemas/acting-plan.schema.json) 包含 `grade`、[ActingOptions](../schemas/acting-options.schema.json)、`track` 和上下文摘要。每个 F 保留实际 `speaker/channel`，独立保存 `actors`。`cue_numbers` 和 `event_numbers` 分别从 1 起指向同一片的表演原词和有效调度事件；`continued_from` 引用同一原行该角色之前的片号，不是图号。`manual` 只表示已采用的设置，未通过的请求保留在 `track.issues`。人名使用规范名，声音仍使用原稿署名。修改表必须绑定 `grade.context_digest`。完整重放校验图位、角色、动作、原词、约束和时钟；`jiang-theatre-acting-trace` 与 `jiang-theatre-acting-group` 是只读交接视图。见[表演说明](ACTING.md)。

## 0.5.1 动态影调

[GradePlan 1.0](../schemas/grade-plan.schema.json) 嵌入完整 `lighting`、[GradeOptions 1.0](../schemas/grade-options.schema.json) 和 `track`。每个 F 持有原词坐标、`signal.raw`、人工合并后的 `target`、平滑后的 `start/end`，以及独立的 `opening/steps/closing` 影调。`look_kelvin` 指画面冷暖参考，不是改写 4A 的 `sources[].kelvin`。单片人工设置必须匹配 `expected_context = lighting.context_digest`。重放校核三轴、峰值、频率限制、保护字段和未采用原因。单镜 `jiang-theatre-grade-trace` 与单组 `jiang-theatre-grade-group` 是局部视图，不能作父计划回读。见[影调规则](GRADING.md)。

## 0.5.0 场景照明

[LightingPlan 1.0](../schemas/lighting-plan.schema.json) 嵌入导演本、[LightOptions](../schemas/light-options.schema.json) 和 `track`。E 为证据序号，L 为场内连续照明状态的全局序号，都从 1 起；F 沿用生效调度顺序。`opening` 在动作前，`steps` 保存片内按先后出现的变化，`closing` 表示动作后。`sources[0]` 是建议主光，无光源时不生成虚假的投影。手工设置必须匹配 `expected_head`。序列化不保存派生的重复导演时间轴；读入时重放版本、词位、方向、时间和冲突。`jiang-theatre-lighting-group` 只供单组交接，不作为计划回读。见[环境照明说明](ILLUMINATION.md)。

## 0.4.6 导演修订

[DirectorBook](../schemas/director-book.schema.json) 保存 `base`、`base_digest`、只追加的 `history` 和 `head`。`base` 是完整旧版生产计划，永远表示 V1；当前结果从修订链复算，不能把 `base.groups` 作为最新版。每份[导演修订表](../schemas/director-edits.schema.json)必须匹配 `expected_revision` 和 `expected_head`；[预览回执](../schemas/director-preview.schema.json)包含表、影响范围、结果摘要和预览摘要。每次采用都按相同规则核对旧版本、当前锁、原文、接戏和实际引用，换时码不会掩盖引用变化。摘要不代替权限控制或数字签名。单组交接视图为 `jiang-theatre-director-group`，不作为上游计划回读。见[修订说明](DIRECTOR.md)。

## 0.4.5 生产组扩展

[ProductionPlan 1.0](../schemas/production-plan.schema.json) 嵌入 3D 快照、[ProductionOptions](../schemas/production-options.schema.json) 和可选 [MediaManifest 1.0](../schemas/production-media.schema.json)。`groups[].shot_ids` 连续覆盖原 C 镜，`pieces[].frame_id` 从 1 起回指原文片；`start_ms/end_ms` 为全剧时钟，`local_start_ms/local_end_ms` 相对组首。图片、音频分别按组编号，`media_index` 是原清单中从 1 起的索引。`blocking_digest` 与 `context_digest` 用于一致性校验，不能证明文件实际存在或内容正确。运行时重算决策、版本、图位、起止状态及预检结果，详见[生产组说明](PRODUCTION.md)。

## 0.4.4 调度计划扩展

[BlockingPlan 1.0](../schemas/blocking-plan.schema.json) 内嵌 3C 快照、空间参数、可选资产包和原稿出场表摘录。`camera_digest` 核对摄影，`context_digest` 核对布局、出场表与资产版本；摘要不是签名。`frames` 与 3B `pieces` 一一对应。每片保留 C 号、T 号、规范行、字符区间、姿态起止、空间动线、机位和诊断。只保存片内事件，不从台词内容增补动作。`check` 重新运行选择和几何检查；`--strict` 另外要求排时可行且没有 `error`。

[BlockingOptions](../schemas/blocking-layout.schema.json) 是可独立提交的布局建议；坐标严格整数，人物从首次已证实出场开始使用指定点，机位按 C 号应用。所有输入限定场次和镜号，不允许任意增人。示例见[平面调度](BLOCKING.md)。

## 0.4.3 摄影计划扩展

[CameraPlan 1.0](../schemas/camera-plan.schema.json) 保存 `timing`、`timing_digest`、`options` 与 `shots`。摄影镜 `shot_id` 自成 C 序列，`timing_ids` 引用原 T 序列，按顺序无遗漏、无重复地覆盖同一份 3B 排时。`focus` 表示镜内主体，`speaker` 与 `audio` 表示声音关系，两者并不总是相同。`cues[].span` 相对 `text / emotion / header` 的原字段，不相对截短预览。`context_id` 只引用同场较早的 T 镜。运行时还会重算决策、检查原文切片、时间轴和运镜约束。资产候选是读取匹配资产包后临时生成的视图，不是绑定字段。详见[摄影决策](CAMERA.md)。

## 0.4.2 排时计划扩展

[TimingPlan 1.0](../schemas/timing-plan.schema.json) 保存完整 `beats` 快照、`beat_digest`、独立 `options` 和 `episodes → segments → shots → pieces`。时间为整数毫秒，字符区间为解析 `text` 字段的 Python `[start,end)`。同一行的多片须从 0 连续覆盖到末尾，不得删去空格。运行时复算估时、差额、切片与整条时间轴，单看 Schema 不能完成这些检查。

`timing check` 验证内嵌计划；`--source` 比对外部原稿和映射，`--beats` 比对完整 3A 版本。`feasible=false` 是可验证的诊断结果，不等于文件损坏。`timing check --strict` 另要求每集都在预算内。旧版镜头对照仅在 `beats.shots`，不得把它的编号或卡片复制到同号排时镜。见[排时说明](TIMING.md)。

## 0.4.1 节拍计划扩展

[BeatPlan](../schemas/beat-plan.schema.json) 是第三部分 A 的独立 1.0 契约，`rules_version` 标识节拍规则，不替换解析引擎版本。`units[].lines` 按顺序保存完整解析正文一次，`beats` 给出来源行、字段、首次命中原词和区间及计数；`shots` 是可选的只读分镜对照，不写回原镜头。运行时核对集场、行序、证据切片及引用覆盖。`beats check` 默认只查内部结构；提供原稿和关联文件时才重建比对。详见[剧情节拍与叙事单元](BEATS.md)。

## 0.4.0 资产包扩展

[资产包](../schemas/asset-pack.schema.json)、[人工修订表](../schemas/card-edits.schema.json)及[对照结果](../schemas/pack-diff.schema.json)均为独立 1.0 契约。资产包记录不可改的行依据、规则生成稿、人工值、成品、镜头引用及上一版摘要。修订表只接受可编辑字段，须对应指定基版；显式解锁后才能修改锁定卡。`pack check --result` 另查分镜摘要、参数、逐镜及正文坐标。见[详细说明](ASSET_PACK.md)。

## 0.3.0 身份核对扩展

[确认表](../schemas/identity-review.schema.json)和[连续性报告](../schemas/continuity.schema.json)各用独立的 `1.0` 版本。前者绑定规范正文摘要、可选来源映射摘要及引擎版本；后者包含 `review`、`identities`、`scenes`、`pending`、`conflicts`。身份合并必须有人工决定支持，状态变化必须属于相应场次，交接人物必须存在。JSON Schema 校验字段，Python 运行时另校验传递关系、状态链和证据范围。见[示例及约束](CONTINUITY.md)。

## 0.2.0 来源追溯扩展

[ScriptDocument 1.0](../schemas/script-document.schema.json) 提供规范正文和 `source_map`。`origins[n-1]` 对应规范文本的第 n 行，`raw_sha256` 针对原始字节，`source_sha256` 针对规范文本。完整坐标规则见[多格式导入](MULTIFORMAT_IMPORT.md)。

下文为 1.0 基线。含映射时，结果和资产索引的顶层使用 1.1，项目库只要有一个项目含映射就用 1.1（映射在各项目内）。无映射时沿用 1.0。内部 `PipelineResult`、`ParseResult`、`Storyboard` 的版本仍为 1.0。1.1 与 1.0 的映射存在性、摘要、行数等由运行时验证，旧读取器需升级后再读取 1.1。旧结果若没有映射，不能反推 PDF 页或字幕时间，须从原件重新导入。

## 文件结构

**生成结果**最外层只接受 `ExportEnvelope`：

```text
kind: jiang-theatre-result
schema_version: 1.0
result: PipelineResult
  ├─ parse: ParseResult
  └─ storyboard: Storyboard
```

模型默认 `extra="forbid"`，所以未知字段不会被静默忽略。这样升级版本时不会出现“程序看似读成功，实际理解错了”的情况。

## 项目库契约 1.0（与结果契约独立）

`project export` 和本地项目库共用 [ProjectLibrary Schema](../schemas/project-library.schema.json)。必填 `kind=jiang-theatre-projects`、`schema_version=1.0`、`active_id` 和非空的 `projects`。项目 ID 为 32 位小写十六进制字符串，库内唯一，`active_id` 必须指向其中一项。项目包含标题、剧本、备注、置顶、带时区的创建与修改时间、`EngineOptions`，不含解析和分镜缓存。跨对象引用、时间顺序与文本大小由 Python 在运行时复核。

项目库不是结果的历史版本，不能送到 `validate`；通过 `project --library <路径> list` 校验并查看。旧浏览器备份只在导入边界做[显式转换](PYTHON_REWRITE.md#备份导入规则)。

## 资产索引 1.0

`AssetIndex` 单独使用 `kind=jiang-theatre-assets`，不向结果或项目库增加字段。以 `source_sha256` 和 `engine_version` 区分原文和解析规则；每条依据记录集号、场次序号、物理行和依据类型。`cast` 以出场表原文行为准，其他依据必须带 `line_id`。模型检查引用关系与行号范围，不能脱离原文证明内容真实。见[字段和验收样本](ASSET_INDEX.md)及 [Schema](../schemas/asset-index.schema.json)。

## 何时修改 schema_version

- 新增可选字段且旧读取器能安全忽略：仍需评估，因为当前读取器默认拒绝未知字段；通常按次版本升级并提供迁移。
- 删除字段、改名、改变含义或单位：主版本升级。
- 只修 bug、不改变 JSON 结构和语义：可保持契约版本，升级 `engine_version` 并添加回归测试。

当前处于 0.x，所有结构变化都必须写入 `CHANGELOG.md` 和本文件，不得悄悄改变 fixture 来掩盖行为差异。

## 黄金样本怎么使用

黄金样本不是把每次输出盲目保存下来。流程应是：

1. 选可公开、覆盖特定规则的最小剧本。
2. 审核 ParseResult 和 Storyboard 确实正确。
3. 固化 JSON 或需要比较的结构化摘要。
4. 修改引擎后运行比较；差异必须人工解释。
5. 行为确实需要改变时，单独提交“代码 + 新结果 + 原因”。

私人剧本库保存在仓库外，只将脱敏、最小化且获得发布许可的样本加入 `tests/fixtures/`。
