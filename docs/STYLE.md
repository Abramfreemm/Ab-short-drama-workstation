# 第四部分 E · 视觉风格与导演表达

**匠之剧场 0.5.4 · 2026-12-28**　[原稿](../tests/fixtures/visual.md) · [声音父版本](SOUND.md) · [灯态](ILLUMINATION.md) · [影调](GRADING.md) · [资产包](ASSET_PACK.md)

沈青穿白衬衫站在木质柜台前，陆遥拿起一把黄铜钥匙。换成水墨表达，钥匙可以用笔触疏密区分形体，但材质仍是黄铜；改成黑白表达，白衬衫仍是原稿里的白衬衫。关灯以后，系统不再要求观众看清钥匙，陆遥的声音仍在。

`style` 在已确认的声音计划上添加画面语言，不生成分镜图片、视频、声音或调色文件。色板是三个有顺序的参考色，不是对人物、服装、道具或现场灯源的重染命令。

## 1. 九套风格

![九套视觉风格：主色、辅色与强调色](style-palette.svg)

| 预设键 | 名称 | 如何处理画面 |
|---|---|---|
| `urban` | 都市电影感 | 写实纹理，按画面前后关系分层。 |
| `realism` | 自然写实 | 保留物件表面与远近轮廓。 |
| `noir` | 高反差悬疑 | 少铺次要区域的细节，强调已有明暗边界。 |
| `oriental` | 含蓄写实 | 柔和边界与细颗粒，保留空间关系。 |
| `cel` | 二维国漫 | 清晰线条和平涂块面。 |
| `cg` | 三维电影 | 以表面粗糙度区别原材质。 |
| `retro` | 复古港片 | 细颗粒和前后分层，不据此推断拍摄年代或地点。 |
| `ink` | 暗调水墨 | 以干湿、疏密表达层次，不把现场改成夜景。 |
| `mono` | 黑白电影 | 用三档灰阶区分层次，不改变物件原有颜色记录。 |

## 2. 同一场戏，先全剧再局部

按[快速开始](../README.md#快速开始)安装，在仓库根目录依次执行。文件默认不覆盖，重复运行请使用新目录。

```bash
jiang style catalog
jiang style palette -o output/catalog.svg
jiang sound plan tests/fixtures/visual.md --strict -o output/studio-sound.json
jiang style plan --parent output/studio-sound.json --preset realism --strict -o output/studio-v1.json
jiang style tune output/studio-v1.json --scene 1 --preset retro --reason "夜场保留细颗粒" --strict -o output/studio-v2.json
jiang style tune output/studio-v2.json --shot 4 --preset cel --reason "钥匙镜用二维轮廓" --strict -o output/studio-v3.json
jiang style diff output/studio-v2.json output/studio-v3.json -o output/shot-change.md
jiang style report output/studio-v3.json -o output/studio.md
jiang style palette output/studio-v3.json -o output/studio.svg
jiang style trace output/studio-v3.json --shot 4
jiang style export output/studio-v3.json --group 2 --strict -o output/studio-g2.json
```

[《最后一张底片》](../tests/fixtures/visual.md)默认得到 **2 场、3 组、10 镜、12 个原文片、20.478 秒**。场头和动作合计 7 处视觉原词，10 片可附加表达，2 片保留原有暗态。C 是摄影镜，F 是原文片，G 是生产组，L 是照明状态，均从 1 起。

| 片段 | 不可改写的依据 | V3 的处理 |
|---|---|---|
| C1 / F1–2 | 1998 年、上海，左侧暖色台灯、白衬衫、木质柜台 | 第一场用复古港片；主光 3000 K 不变。 |
| C3 / F4 | 沈青、陆遥同框 | 保持两人的原位置，强调色避开服装与肤色。 |
| C4 / F5 | 黄铜钥匙有本片图位 | 按二维轮廓突出识别特征，不替换黄铜材质。 |
| C4 / F6 | 同一摄影镜，后片没有钥匙图位 | 仍用二维表达，但不复制上一片道具、人物脸部或黄铜证据。 |
| C6 / F8 | L2 → L3 → L4，关灯转黑场 | 不追加风格或虚构补光。 |
| C7 / F9 | 明确黑场，陆遥说“他就在门口。” | 保留原声，不追加可见表演。 |
| C8–10 / F10–12 | 第二场上海街道，许宁蓝色外套、电话及脚步声 | 回到全剧写实设置；不把电话声当成一张新面孔。 |

V2 → V3 只改变 F5、F6。局部设置按 **单镜 > 场次 > 全剧 > 资产默认** 依次选择，每次替换该层完整快照，不跨层拼接字段。光源开关、明确画面要求、资产锁与导演锁优先于偏好。`--scene` 是全剧场号，不是每集从头数的场号。

## 3. 独立配置与项目设置表

```bash
jiang style profile --preset retro --name "旧城 98" --palette "#24302A" "#E8D8BB" "#AC4229" --contrast soft --depth selective -o output/old-town.json
jiang style plan tests/fixtures/acting.md --profile output/old-town.json --strict -o output/old-town-letter.json
jiang style settings output/studio-v3.json -o output/studio-settings.json
jiang style apply output/studio-v1.json --options output/studio-settings.json --reason "沿用完整设置" --strict -o output/copied.json
jiang style check output/copied.json --parent output/studio-sound.json --source tests/fixtures/visual.md --options output/studio-settings.json --strict
```

- `profile` 是跨剧本配置。名称 1–32 字符，限汉字、英文字母、数字及词间单个空格。主、辅、强调色均为不同的大写 `#RRGGBB`；命令中加引号。`monochrome` 只能配灰阶。媒介与纹理组合为 `live` + `clean/grain`，`cel` + `clean/ink/flat`，`cg` + `clean/pbr`。层次为 `layered/selective/deep`，反差为 `soft/balanced/bold`。名称仅供识别，不当作剧本或生成指令。
- `settings` 导出当前设置，不含历史和原稿。带场镜修改时绑定 `sound.context_digest`；任何声音、上游表演或导演版本变化后需重新核对。`apply` 用整份设置替换当前设置，不合并旧项。只改一项请用 `tune`。
- `plan --parent` 首选完整 4D，也接受 4C、4B、4A、3F、3E，缺失部分按默认参数建立。裸剧本或 `--library` / `--id` 可配同源 `--pack`。若提供 4D，`--source` 只校验同版原稿，不改已确认的声音标记。
- 兼容旧资产风格 `都市电影感`、`urban_cine`、`hk_retro`、`guofeng_dark`、`cel_comic`。不猜陌生风格文本，未映射时先留白，需显式选方案。4E 只写视觉附注，不修改旧卡片的画风或参考图提示词。切换媒介后实际素材是否适配仍需人工核验。

## 4. 恢复和拒绝路径

```bash
jiang style tune output/studio-v3.json --shot 4 --clear --reason "撤去镜头例外" --strict -o output/studio-clear.json
jiang style restore output/studio-v3.json --version 1 --reason "恢复初稿" --strict -o output/studio-v4.json
jiang style diff output/studio-v1.json output/studio-v4.json -o output/restored.md
jiang style tune output/studio-v3.json --shot 7 --preset cg --reason "黑场保护反例" -o output/dark.json
jiang style check output/dark.json --strict
```

最后一条故意返回 **2**。C7 是黑场，强制指定风格不生效；普通模式另存诊断，严格写入不产生文件。`restore` 追加新版本，V4 与 V1 画面安排相同，历史摘要不同。恢复不会解除导演锁或资产锁。只允许比较声音父计划完全相同的两个方案。

- `--clear` 删除本层设置，回到下层。`--disable` 保留上游内容但不追加建议。全局关闭不与局部规则混用；有例外时可另建 `plan --disable`。重复设置、空场、无效镜号及过期设置直接拒绝。最多 64 版，每版不超过 512 条局部请求，视觉原词不超过 20,000 条。长项目请分集处理。
- 对锁镜、无主光、涉及暗态的切换、灯态冲突、图位待核或片内相互矛盾的画面模式，不追加视觉建议。全剧和场次设置跳过这些片；整段均不可用则提示。明确指定单镜时检查全部原文片，任一片受保护或冲突则该单镜设置整项不采用。
- “画面为黑白”“画面为二维动画”等明示限制从命中片持续到同场下一条同类指示，换场重置。原稿与全剧或场次偏好不符时，普通模式在冲突片保留原稿约束，其余可用片仍可采用，严格模式拒绝含待核项的计划。锁定身份卡对其妆造图也有效。色板不替换原始衣料、道具或明确的场景颜色。
- 年代、地域是有限词表识别的文字线索，不是历史考据。衣着和材质原词不自动跨片归人，连续性依靠实际图位与资产版本。仅保留完整原字段中的 Unicode 半开区间，跨片词按末字归属。复杂转述、嵌套画面、含混指代可能漏识别。重复集号导致上游声画场序错位时明确拒绝，须按集归并后重建父计划。
- `trace` 和 `export` 附带对应镜或组的原稿依据、有效配置、局部修改与既有交接，不能作为完整计划回读。完整计划含剧本和人工理由，外发前注意隐私。色板命令只画实际生效的 1–32 套方案，不传计划则画全部预设。摘要用于一致性校验，不是签名。

## 5. Python API

```python
from jiang_theatre import StyleEdit, StyleOptions, build_style_plan, style_preset

base = build_style_plan("内 客厅 夜\n林晚：周太太，我签。", strict=True)
edit = StyleEdit(shot_id=1, profile=style_preset("ink"), reason="只改构图质感")
settings = StyleOptions(expected_context=base.sound.context_digest, edits=(edit,))
revised = base.revise(settings, reason="试水墨", strict=True)
restored = revised.restore(1, reason="恢复原案", strict=True)
assert restored.track == base.track and restored.sound == base.sound
assert restored.revision == 3 and restored.context_digest != base.context_digest
```

## 6. 验收记录

Windows / Python 3.13.14 本地回归：原 1,723 项加 165 项，合计 **1,888 项通过**。全项目语句覆盖率 98%（取整）。使用上版正式 Wheel 生成的四份声音计划复算，原 31 份 Schema 保持不变。本版新增跨剧配置、项目设置表、风格计划三份契约。专项用例覆盖九套预设、三集身份与妆造接续、跨镜听者、资产和导演锁、暗场与人工影调、复合画面约束、恢复及错误输入。

[配置测试](../tests/test_visual_profiles.py) · [原词识别](../tests/test_visual_evidence.py) · [上游约束及版本测试](../tests/test_visual_plan.py) · [命令行测试](../tests/test_visual_cli.py)
