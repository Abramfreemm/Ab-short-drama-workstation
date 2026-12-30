# Python 核心架构

本文描述已经交付的 Python 实现。[工作台架构决策](WORKSTATION.md)单独记录目标架构、依赖方向与信任边界，[路线图](ROADMAP.md)列明尚未实现的阶段。

## 设计目标

1. **确定性**：同一文本和同一 `EngineOptions` 产生相同 JSON，不嵌入当前时间或系统随机数。
2. **可追溯**：每条台词和动作都有 `source_line` 与 `line_id`，分镜保留这些 ID。
3. **边界纯净**：Parser、Pacing、Storyboard、Lighting 不读写文件、不访问网络、不知道 CLI 或 UI。
4. **可替换交付**：JSON 是首个稳定交付格式，未来 OOXML、Web/API 只作为适配器。
5. **安全默认值**：默认无网络、无密钥、无隐式覆盖、无任意路径输出。

## 模块职责

| 模块 | 职责 | 不允许做什么 |
|---|---|---|
| `models.py` | 对外数据契约、字段约束、时间码和覆盖校验 | 业务解析、I/O |
| `text.py` | 纯文本归一化、大小、行数及控制字符约束 | 路径、文件、网络 |
| `parser.py` | 分集分场、元数据剥离、台词/动作/VO、人物统计 | 运镜、网络、随机数 |
| `assets.py` | 复用解析器和出场表规则，输出[资产候选与证据](ASSET_INDEX.md) | 推定同一实物、图像生成、文件读写 |
| `beats/` | 剧情线索、连续正文单元、原词与逐镜对照、分场阅读报告 | 改写剧本、运镜、时长或资产引用 |
| `pacing.py` | 既有分镜的节奏预设、基础估时、切段阈值和拟合 | 修改台词内容 |
| `timing/` | 从节拍计划精确切片、保护语速、按集拟合、硬限分段及逐镜追溯 | 修改旧分镜、绑定资产或请求服务 |
| `timing_cli.py` | 读取文件及项目快照、转换秒数、校验与原子导出 | 决定切片或分配预算 |
| `storyboard.py` | 镜头分组、稳定种子、接戏、时间码、总装 | 文件存储、AI 请求 |
| `lighting.py` | 剧情信号与光源动机，输出结构化光影参数 | 直接拼接 HTML |
| `pipeline.py` | 用例编排：文本 → ParseResult → Storyboard | 命令行参数解析 |
| `security.py` | 文件大小/编码/JSON/路径/原子写入与敏感字段边界 | 剧本理解 |
| `cli.py` | 单文件、批处理、结果校验、Schema 生成 | 承载领域规则 |

## 5A 应用层

`jiang_theatre.workbench` 是[离线业务入口](SERVICE.md)，由调用方显式导入，不向纯领域顶层注入存储依赖。`workbench/service.py` 绑定工作区与项目、读取当前导演本、截取单镜、请求本机确认并协调提交；`contracts.py` 定义交接视图；`report.py` 只把相同预览转成可读差异。`workbench_cli.py` 负责终端与文件参数。它和其他应用调用者不自行计算图号或时码。

3F 的 `preview_revision`、`adopt_preview` 分别负责预演、重放并逐字段复核修订。`security.exclusive_writer` 在项目库与导演本之间复用同一种本地排他写入约定。正式提交只发布一份完整的导演本，回执由该次提交构造，未建第二份权威版本库。外部保存的回执不能替代当前导演本。

## 5B.1 本地工作区

`jiang_theatre.storage.workspace` 提供显式的本地 SQLite 工作区，不替代纯领域模块，也不成为默认存储。它把项目输入保存为不可变载荷，把 3F 导演本保存为基线加只追加版本链；事务、外键、触发器、应用标识和结构版本共同限制直接误写。`WorkspaceStore` 负责导入、重建对象、条件提交、单镜投影维护、任务账本、备份与恢复，`workspace_cli.py` 只做参数和文件适配。`workbench/sqlite.py` 的 `SqliteWorkbench` 与 `workbench/service.py` 共用单镜、预览及回执规则，由可信宿主注入确认入口，在数据库事务外等待确认、事务内条件提交。`shot_projections` 是可由当前导演版本重建的派生缓存，命中失败或损坏时回退到完整重放，不能替代权威校验。`workbench/tasks.py` 执行本地 `media-check`：只读取显式本地媒体根，任务租约和尝试账本由 `WorkspaceStore` 条件更新。`local_api.py` 是传输层适配器，固定一个工作区，只暴露已授权的查询、预览、宿主确认下的提交和任务接口，不包含业务规则或任意路径入口。`workbench_ui/` 是由 `local_api.py` 固定白名单提供的原生工作台静态页，不直接持有领域规则；`mcp_server.py` 是只读 MCP stdio 适配器，只映射项目、导演本、单镜和预览用例。`agent_bridge.py` 是受控 MCP stdio 客户端：从显式宿主配置启动服务、只接受只读工具，并处理超时/取消/错误；不持有宿主令牌。见[本地 SQLite 工作区](DATABASE.md)、[事务提交](SQLITE_WORKBENCH.md)、[单镜投影](READ_VIEWS.md)、[离线任务](OFFLINE_TASKS.md)、[本地回环 API](LOCAL_API.md)、[只读 MCP 工具](MCP.md)和[Agent Bridge](AGENT_BRIDGE.md)。

## 主数据流

```text
str
 └─ parse_script() → ParseResult
      ├─ EpisodeInfo / Scene / SourceLine / Character
      └─ source_sha256
           └─ generate_storyboard(options)
                ├─ pieces_for_scene()：长台词拆成语义 Piece
                ├─ fit_episode()：二分拟合，台词语速有硬下限
                ├─ build_buckets()：按内容切段，不硬截时长
                ├─ design_lighting()：剧情信号 → 光线参数
                └─ Shot / Segment：稳定选择 + 相邻主体去重
                     └─ PipelineResult → ExportEnvelope
```

## 关键修正

旧版先给单句时长设置上限，再切镜头，极端长台词会失去真实语速。新版顺序相反：

```text
原台词 → 语义切块 → 每块按语速计时 → 语速下限保护 → 分段 → 分镜
```

目标分段时长是切段阈值，不是删除内容的理由；每集目标时长也是上限。若可播语速下仍超时，结果保留全部台词并添加 `warnings`，而不是静默压缩。

## 多格式导入（第二部分 C）

`importers.read_document()` 在文件适配层解码，生成 `ScriptDocument(text, source_map)`。`provenance.py` 只定义不可变数据和校验；核心引擎不读取文件。字幕来源用于区分未署名对白与普通文本动作。CLI 负责将映射附在结果、资产和项目快照中。反查链路为 `shot_id → line_ids → source_line → Origin`，见[格式与来源坐标](MULTIFORMAT_IMPORT.md)。

## 身份与状态（第二部分 D）

[连续性模块](CONTINUITY.md)复用解析结果、道具词位和来源表。它把场内称谓、每个道具词位作为观察节点；候选只供核对，人工 `same` 决定才建立等价关系，`different` 排除整组。状态按原文顺序重放，入场继承与当场证据分开存储。`continuity` 不修改 `build` 的输入或既有资产索引。

## 剧情节拍（第三部分 A）

[beats](BEATS.md)只在 `ParseResult` 上建立剧情线索和连续 `NarrativeUnit`，每个节拍保留原文字段和字符偏移。它不承担镜头时长、景别或最终摄影机决定；有分镜时以 `ShotLink` 只读对照重复引用。后续语速安全和分段拟合应保持 `NarrativeUnit → Piece → Segment → Shot` 链路。

## 语速与逐集排时（第三部分 B）

[独立排时](TIMING.md)沿用上述节拍和原始字段，分四步：`meter` 计算固定停顿以及自然、最低两套时长；`splitter` 按原始下标切出能容纳的片段；`schedule` 按集分配整数毫秒，再按场确定分段和排时镜；`plan` 独立核查字符覆盖并复算结果。格式化和导出分离，核心无 I/O。

旧 `build` 保留原有分段阈值与 5 秒保底。新 `timing` 输出内容时间轴，单段受硬上限约束，不用填充时间伪装真实对白。排时镜只表示内容占用的时间，不决定运镜或覆盖旧 `Shot`。

## 摄影决策（第三部分 C）

[摄影模块](CAMERA.md)直接消费 `TimingPlan`。`cues` 按切片提取动作、括注、场头和剧情证据；`coverage` 在同场的有限对话上下文中决定看谁、听谁；`grammar` 决定构图与运镜；`plan` 保留完整时间轴并复算决策。`references` 从同版历史资产包按来源复核候选，不修改卡片。文件读写仅由 `camera_cli.py` 承担。

原 `build` 的摄影镜、3B 的 T 排时镜与本版 C 摄影镜是三个编号空间。摄影方案之间按 T 对齐；不能把旧镜号用作新镜的素材绑定。该阶段不解算坐标、视线方向或轴线。

## 平面调度（第三部分 D）

[调度模块](BLOCKING.md)把 3C 的每个 C 镜映射回 T 镜和原文片。`inputs` 复核原件和可选历史资产；`events` 只解析现场括注及动作；`state` 在同场按片维护位置、朝向、视线与持有人。`geometry` 负责整数几何，`rig` 按人物轴布置机位、检查运动全程；`plan` 复算所有片段，`diagram` 与 `report` 分别输出静态 SVG 和 Markdown。只有 `blocking_cli.py` 处理路径和读写。

这是独立的平面预演数据，不写回 3C。换场重置坐标，原稿与同版资产包仅提供校核或姓名词表，不会把出场表或历史镜号变为强制站位。真实三维场地、遮挡、镜头焦距及素材绑定不在此模块内。

## 生产组与素材引用（第三部分 E）

[生产模块](PRODUCTION.md)先用 `bindings` 逐片区分真实声源、可见人物、妆造和道具词位。`grouping` 将各 C 镜的唯一图音需求、版本互斥和组首站位成本输入有界动态规划，`boundary` 根据动作前后状态派生开场图，`plan` 负责完整覆盖、编号、接戏和重放。`report` 生成只读报告及单组交接数据，`media` 仅检查清单的词法和版本。根包导入不触及扫描器；`production_cli.py` 在用户明示目录时才交给 `production_files.py` 读取本地文件。旧版项目、排时、分镜及调度定义不变。

## 导演修订与影响分析（第三部分 F）

[导演模块](DIRECTOR.md)以只读 3E 计划为根。`shots` 校核摄影和本镜原片的可播时长，`timeline` 以受影响场次为调度重放单元，沿用旧版动线、镜头号和切点。`materials` 合并组级与单镜级替换；`impact` 依据真正使用的媒体条目和镜头内容而非文件索引判断变化，分离绝对时码平移及相邻组提示。`history` 以父版本与内容摘要校验修订表，重放时只保留还会被恢复的版本和当前有效结果，不保存互相矛盾的两套分镜。`director_cli.py` 在明确指定目录后才进入文件核验。

## 场景照明（第四部分 A）

[环境照明](ILLUMINATION.md)与旧 `build` 的段级光影并存。`illumination/evidence` 按原文字段提取证据，`profiles` 在证据不足时给出场地建议，`state` 按同一场的事件维护开关与光源。`geometry` 负责从世界轴转换到画面轴及面部朝向；`plan` 读取 `DirectorBook.current`，按短语的末字定位到原文片，校验并重放灯态。`report` 与 `diagram` 只生成字符串或单组数据。文件 I/O 限于 `illumination_cli`。照明结果不修改导演历史、媒体或既有镜号。

## 剧情情绪与动态影调（第四部分 B）

[影调模块](GRADING.md)持有只读 `LightingPlan`。`grading/signals` 从完整原字段提取逐片提示，`curve` 只按本片时长和之前的三轴值递推。`tones` 计算受保护的候选参数，`plan` 在全场范围内比较峰值，先检查强调能否在下一片结束前恢复，再分配有限名额。理论峰值、实际强调和未采用的人工请求分别保存。`report` 扩展单组与单镜交接，`diagram` 把片尾值交给 `chart` 绘制独立 SVG。核心不依赖文件、界面或外部模型，文件边界由 `grading_cli` 负责。

## 人物表演（第四部分 C）

[表演模块](ACTING.md)读取 `GradePlan`。`acting/evidence` 逐行提取明确动作与现场括注，`directions` 根据景别、角色任务和情绪强度给出有限选项。`plan` 使用当前导演本的片级图位和调度人物取交集，不用发言人代替取景主体。连续性只沿同一行同一身份的自然表演传递，单片人工设置不向后扩散。`report` 给已有 4B 交接附加本组记录，`acting_cli` 负责输入、调节表和原子写入。无额外仓储、媒体读取或模型依赖。

## 对白与声音导演（第四部分 D）

[声音模块](SOUND.md)使用 `ActingPlan` 及可选的同版规范原稿。`soundscape/voices` 区分原发言人、声源标记与表达依据；`evidence` 只取明确写出的现场声，`rhythm` 提供标点和重音的原行位置。`plan` 将 3B 的固定成本和可播下限对到 3F 生效片长，按原行连续处理，组边界不重置。整行请求先检查全行，不能局部采用。`report` 在 4C 局部交接上增加声片数据；`soundscape_cli` 处理读写。没有媒体依赖和第二条排时时钟。

## 视觉风格与导演表达（第四部分 E）

[风格层](STYLE.md)只读取完整声音方案和生效镜头。`visual/profiles` 定义可移植快照与媒介约束；`evidence` 从场头、动作和现场括注取原词；`constraints` 根据片级图位、资产锁、4A–4D 记录逐片建立边界。`plan` 按镜、场、全剧和默认来源决定实际表达。每版只保存设置与父版本关联，不复制整份导演本；恢复也是新版本。`report` 交接使用本镜或本组的有效快照和引用，`palette` 输出无外部资源的静态色板，`visual_cli` 负责文件读写。偏好不改写资产提示词或影调数值。

## 资产提示词（第二部分 E）

[资产包模块](ASSET_PACK.md)在同一份剧本上重放身份决定和分镜，按正文位置区分状态版本。`cards.py` 组装卡片依据、逐镜引用，`details.py` 提取可定位的原词，`prompts.py` 生成三条提示文本，`engine.py` 应用修订和锁定并比较版本，`contracts.py` 校验，`export.py` 只输出 Markdown 字符串。核心不读取磁盘、不请求模型。CLI 处理项目库和文件边界；`pack` 不改写原分镜。

## 后续扩展点

- `dialects.py`、`knowledge/`：版本化数据表，不污染流程代码。
- `ai/`：可选 LLM 适配器，输出必须经独立 Schema 校验，核心失败可降级。
- `exporters/`：只消费公开模型，OOXML 必须做 XML 非法字符清理和真实 Office 测试。
- `local_api.py`：已完成的标准库回环 HTTP 适配器；多人授权和跨机器服务属于未来服务端，不属于核心引擎。

## 本地项目库（第一部分）

`storage/` 已实现文件仓储：`ProjectStore` 管理一个显式指定的本地库；`ProjectLibrary` 在同一个快照中约束项目列表和当前 ID；`legacy.py` 只迁移浏览器备份中支持的输入字段。项目 ID 和时间只存在于存储层。`project build` 将 `project.script` 与 `project.options` 传给上面的生成流程，不向领域模块引入文件读写。

详见[五部分重写与第一部分验收](PYTHON_REWRITE.md)。
