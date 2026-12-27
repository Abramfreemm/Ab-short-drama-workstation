# 第三部分 F：导演局部修订、锁镜与恢复

**匠之剧场 0.4.6 · 2026-12-27**　[修订表](../schemas/director-edits.schema.json) · [预览回执](../schemas/director-preview.schema.json) · [导演本](../schemas/director-book.schema.json)

`director` 以 [3E 生产计划](PRODUCTION.md)为 V1。导演可以先试改一镜，看到影响范围后决定是否另存新版。**原计划始终保留，恢复也是新增一版。** 这是离线分镜编辑器的 Python 核心和命令行，不是成片剪辑器，不触发模型、上传、扣费或删除已生成的视频。

## 一次修改牵连了谁

[《还钥匙》剧本](../tests/fixtures/blocking.md)中，程舟拿起钥匙，递给林晓。接着林晓说：“明天开门的人就不是我了。”原来的 C7 对准钥匙。导演希望把镜头移到林晓脸上，同时保留取钥匙、递钥匙的动作。

**摄影只改 C7，交接单却要核对 C7 和 C8。** 原图 2 是程舟、图 3 是林晓。换成林晓反应近景后，她提前成为首片需要的人物，变为图 2。C8 的发言人、景别和机位没有变化，但它使用林晓的图号必须随之更新。若 C8 已锁，该操作会在预览中被阻止，不能直接保存。若只锁 C12，换主体可以正常采用。

以标准节奏、上游段长 8 秒、生产组上限 8 秒且要求参考音位为基准。下表每行与上一版比较：

| 版本 | 导演操作 | 需更新交接 | 仅平移时码 | 总时长 |
|---|---|---|---|---:|
| V1 | 自动计划：17 镜、18 片、6 组 | — | — | 36.440 秒 |
| V2 | 锁定 C12，保留林晓回答“嗯”的镜头 | 无 | 无 | 36.440 秒 |
| V3 | C7 钥匙特写改林晓反应近景，C8 更新人物图号 | G3 | 无 | 36.440 秒 |
| V4 | C7 从 3,400 缩到 3,000 毫秒，两个动作片各从 1,700 变为 1,500 | G3 | G4、G5、G6 | 36.040 秒 |
| V5 | C13 跟拍改固定机位，不改变林晓起身走向门口的动作 | G5 | 无 | 36.040 秒 |
| V6 | 恢复 V3 的内容 | G3、G5 | G4、G6 | 36.440 秒 |
| V7 | 恢复 V1 的内容，继续保留当前 C12 锁 | G3 | 无 | 36.440 秒 |

直接比较 V1 和 V5：G1、G2 内容与时码不变；G3、G5 更新交接；G4、G6 只平移。G4 是 G3 的同场下一组，还会列入接戏复核。将 V1 和 V7 对照：**无镜头变化、无时间平移、无交接更新，仅多一把 C12 锁**。V7 没有覆盖 V1–V6。

另外两个例子：

- 将 C6 由程舟过肩反打切至林晓侧面听者镜，画面为林晓，声音仍为程舟的“我一直带在身上。”，声画关系从同期改为画外续声。没有让听者代说台词。
- [《站台》](../tests/fixtures/continuity.md)第三集的 C7 缩至 1,000 毫秒，整剧从 12.541 秒变为 12.391 秒。仍只在原摔碎手机片引用 `prop.p5.1.v2`。按审定身份指定林晚时，原文“林总”和她的原始声源不被改名。

## 快速上手：起草 → 预览 → 采用

以下命令在已按[安装说明](../README.md#快速开始)准备好的源码根目录执行。使用独立案例包时，先将其解压，把 `$base` 设为解压后的 V1 路径。只安装 Wheel 不会附送剧本或案例。可直接接入已有 3E 计划；若要从头得到同一份 8 秒计划，请按 [3E 复现命令](PRODUCTION.md#复现命令) 建立原计划，随后设 `$base = "$run/plan.json"`。直接用裸剧本会重新选择自动节奏，不保证与这份基准同组。

```powershell
$py = '.\.venv\Scripts\python.exe'
$base = 'output/第三部分F-导演修订/0.4.6/V1-还钥匙-原计划.json'
$dest = 'output/director-' + [guid]::NewGuid().ToString('N')
& $py -m jiang_theatre director check $base --strict
& $py -m jiang_theatre director sheet $base --shot 7 --subject reaction --name 林晓 --size 近景 --lock 12 --reason '看林晓接钥匙时的反应，锁住后续回答。' -o "$dest/edit.json"
& $py -m jiang_theatre director preview $base --sheet "$dest/edit.json" --markdown -o "$dest/review.md"
& $py -m jiang_theatre director preview $base --sheet "$dest/edit.json" -o "$dest/receipt.json"
```

先看 Markdown 的变化表、组首站位、接戏和冲突。两份预览应对应同一个摘要。这里将锁定与修改合在一笔，所以 V2 内容等同于上表 V3，但历史摘要不同。若决定采用，继续：

```powershell
& $py -m jiang_theatre director apply $base --preview "$dest/receipt.json" --sheet "$dest/edit.json" --strict -o "$dest/v2.json"
& $py -m jiang_theatre director check "$dest/v2.json" --base $base --strict
& $py -m jiang_theatre director report "$dest/v2.json" -o "$dest/shooting.md"
& $py -m jiang_theatre director diff "$dest/v2.json" --from 1 --to 2 -o "$dest/diff.md"
& $py -m jiang_theatre director history "$dest/v2.json"
& $py -m jiang_theatre director map "$dest/v2.json" --group 3 -o "$dest/g03.svg"
& $py -m jiang_theatre director export "$dest/v2.json" --group 3 --strict -o "$dest/g03.json"
```

`preview` 默认写出 JSON 回执；`--markdown` 改为输出报告，不是可采用的回执。发现锁冲突、新增越轴等可展示的冲突时，预览保留诊断，命令返回 `2`。没有原文依据、语速越界、无效命令或媒体目标不存在时，可能在构建候选前直接拒绝，不创建输出。`apply` 会重放核对完整回执；传 `--sheet` 还会逐字段确认原修订表没有变化。出错时不要继续执行后续命令。所有写出使用新路径，不覆盖已有文件。

### 恢复或解除锁定

```powershell
& $py -m jiang_theatre director sheet "$dest/v2.json" --restore 1 --reason '采用原钥匙特写。' -o "$dest/undo.json"
& $py -m jiang_theatre director preview "$dest/v2.json" --sheet "$dest/undo.json" -o "$dest/undo-preview.json"
& $py -m jiang_theatre director apply "$dest/v2.json" --preview "$dest/undo-preview.json" --strict -o "$dest/v3.json"
& $py -m jiang_theatre director diff "$dest/v3.json" --from 1 -o "$dest/restored.md"
```

`--restore 1` 恢复目标版的构图、时长、机位、角色站位和媒体层，保留当前锁。不能用恢复绕过镜头保护；也不允许恢复已被修好的越轴错误。只想解除 C12 时，单独起草 `--unlock 12`，预览采用后再在下一版改镜。重做可以另起一份恢复到被撤销版本的修订表。没有变化的恢复不产生空版本。

## 操作边界

| 目的 | 修订表或命令 | 校验规则 |
|---|---|---|
| 摄影与构图 | `--shot 7 --size 近景 --angle 侧面 --movement 固定` | 不跨集场，不新增人物。过肩要有明确对手，主观要有视线，跟拍不能借别人的位移，短于 1.8 秒的镜头只能固定。 |
| 切换主体 | `--subject reaction --name 林晓` | 支持 `person / reaction / speaker / listener / pair / prop / environment`。`speaker` 和 `environment` 不给姓名。现场人物按调度规范名指定，动作镜须有原词，听者须有同场近期发言依据。VO、远端声音不提供人脸证据。 |
| 调整镜长 | `--shot 7 --duration-ms 3000` | 在本镜各片可播下限与自然时长之间按整数毫秒分配；不向邻镜借时。检查原段容量、每集预算、G 组时长及运镜要求。只保留原时间轴的内容顺序，不保证绝对时码不变。 |
| 修改机位 | `--camera 7 431 481`；运动镜另给 `--camera-end X Y` | 沿用 3D 的轴侧、轨迹、对话左右与相撞检查。不将固定机位伪装成移动机位。 |
| 角色起点 | `--actor-start 2 程舟 420 350` | 在场次 2 有实际出场依据时生效；是本场人物初始位置，不是任意片内瞬移。坐标为 0–1000 × 0–700 平面建议值。 |
| 锁定 | `--lock 12 --lock 17` | 保护镜头设计、镜长、逐片引用、空间及相关接戏状态。锁不钉死绝对时刻；单纯的全局平移不会使锁失效。 |
| 版本核对 | `check --base 原计划 --head 已知摘要` | `--base` 核实指定生产计划，`--head` 核实指定历史头。二者均可省略，但仅验证自洽不提供来源认证。 |

单份 JSON 可以批量提交多项 `shots`、`actors`、`cameras` 和 `media`，一次全过才采用。同一目标的字段要合并到一项，不能重复。锁定可以与修改同笔提交，保护的是修改后的状态。解锁、恢复必须分别独立提交。一次最多 128 条镜头、机位、人物、媒体修改（各自计数），每类锁操作最多 512 项。每个导演本最多追加 128 次，并限制累计重放规模。大项目宜按集管理。

**固定分组是有意的限制。** 3F 不把一份手动锁表套用到新的 T/C/G 编号。要改变切点、模型容量、原剧本、角色归属或造型版本，请回上游生成新的 3E 基线并初始化新分支。单个镜头编辑会重放所属场的连续性，按真正变化的内容列出交接更新。读取历史仍会验证基线及整条修订链，不是对全剧的常数时间操作。

## 用自己的图片或参考声音

`--group` 选当前 G 组，`--for-shot` 可进一步限定本组某一 C 镜。只替换当前采用的同一张卡、同一修订的本地文件，不改人设。优先顺序是**单镜 → 全组 → 原清单**。例如，使用有权使用的两张林晓参考图，一张给 G3，另一张只给 C8：

```powershell
$root = 'my-local-references'
& $py -m jiang_theatre director sheet $base --group 3 --kind image --card character.c1.1 --media-root $root --file '人物/林晓.png' --reason 'G3 采用审定图' -o "$dest/picture.json"
& $py -m jiang_theatre director preview $base --sheet "$dest/picture.json" -o "$dest/picture-review.json"
& $py -m jiang_theatre director apply $base --preview "$dest/picture-review.json" --media-root $root -o "$dest/picture-book.json"
& $py -m jiang_theatre director sheet "$dest/picture-book.json" --group 3 --for-shot 8 --kind image --card character.c1.1 --media-root $root --file '人物/林晓近景.png' --reason '仅换 C8 的近景参考' -o "$dest/closeup.json"
```

最后一条只是起草，仍须对新导演本预览、核对并采用。改音频用 `--kind audio`，只允许替换已有的署名人物音位。清除显式层用 `--clear` 代替 `--file` 和 `--media-root` 起草，若采用时恢复了文件引用，需要重新指定根目录。只有底图必须整组一致；同卡不同拍摄参考会占不同图音位，并分开记录各自片号。无法在固定 G 组容量内编排时拒绝。

- 文件大小、结构、路径、摘要和链接限制沿用 [3E 媒体保护](PRODUCTION.md#如何准备真实媒体)。真实文件在 `sheet --file` 时读取，产生新文件引用的 `apply` 还会重验。历史反映的是引用而非字节备份，请自行保留旧媒体。
- `--strict` 要求整份当前计划没有逻辑阻断，但允许缺图。`--require-media --media-root 目录` 同时要求无阻断、无缺项且当前使用的文件以及显式备用层均通过磁盘核验。仅在校验时成立，不证明素材语义或演员授权。
- 计划、交接和报告可能含剧本、修订理由、相对路径及人物提示词。单组导出不附整本历史或无关组文件，不代表完成隐私脱敏。勿在理由中填写凭证。

## Python 接口与历史语义

```python
from jiang_theatre import (
    DirectorSheet,
    ShotEdit,
    apply_revision,
    build_production_plan,
    preview_revision,
    restore_sheet,
    start_direction,
)

v1 = start_direction(build_production_plan("内 门厅 日\n甲：明天见。\n乙：走吧。"))
request = DirectorSheet(
    expected_revision=v1.revision,
    expected_head=v1.head,
    reason="把第一镜改为仰拍。",
    shots=(ShotEdit(shot_id=1, angle="仰拍"),),
)
preview = preview_revision(v1, request)
preview.require_safe()
v2 = apply_revision(v1, request, expected_result=preview.record.head, strict=True)
v3 = apply_revision(v2, restore_sheet(v2, 1, "恢复初稿。"))
assert v3.current == v1.current
assert v3.at(2) == v2.current
assert v3.head != v1.head
```

`book.base` 永远是 V1；`book.current` 是从历史重放的当前生效结果。`at(n)` 读取历史内容，`diff(i,j)` 比较两个有效版本，不累计已经撤销的变化。`changes` 逐镜注明摄影、调度、时长、图音引用、接戏或诊断；`rebuild_groups` 和 `shifted_groups` 互斥，而 `review_groups` 是独立的同场接戏提示。纯 Python 核心不碰磁盘，文件检查由 CLI 适配层执行。

每次预览绑定当前父版本与摘要。同源但分叉的 V2 不能交换回执。重放会验证每条指令、影响、结果及历史头，拒绝修改后的回执。摘要用于一致性检查，不是数字签名或多人访问控制。本地版本可以显式分支，不做自动合并或远端费用估计。

## 验收与下一步

Windows、Python 3.13.14，基线 1,059 项，本轮新增 **141 项**，合计 **1,200 项通过**，全工程语句覆盖率 **97%**。Ruff、严格 mypy、Bandit 与 `pip check` 通过。3F 另做 Python 3.11 目标静态检查，未声称在 3.11 解释器上运行过。验证用的 PNG 和 PCM WAV 仅存在于测试临时目录，不作为创作素材交付。

[镜头与时长测试](../tests/test_director_shots.py) · [媒体替换测试](../tests/test_director_materials.py) · [锁定与历史测试](../tests/test_director_history.py) · [端到端命令测试](../tests/test_director_cli.py)

至此，[五部分重写计划](PYTHON_REWRITE.md)第三部分 A–F 的离线范围已完成。[第四部分 A](ILLUMINATION.md) 直接使用本版生效的分镜、机位和图位规划场景照明，不重新编号或改词。
