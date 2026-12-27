"""A locally readable, copy-friendly view of an asset pack."""

from __future__ import annotations

import re
from html import escape

from jiang_theatre.asset_pack.contracts import AssetPack

_NAMES = {"character": "人物身份", "look": "妆造", "scene": "场景", "prop": "道具"}
_LABELS = {
    "age": "年龄",
    "look": "服装",
    "injury": "伤势",
    "hair": "发型",
    "makeup": "妆容",
    "face": "面部",
    "build": "体态",
    "distinctive": "识别特征",
    "location": "地点",
    "time": "时段",
    "interior": "内外景",
    "weather": "天气",
    "furniture": "陈设",
    "layout": "布局",
    "material": "材质",
    "color": "颜色",
    "shape": "形状",
    "detail": "细节",
    "size": "大小",
    "condition": "状态",
}
_STATES = {"damaged": "损坏", "restored": "修复"}


def _block(text: str) -> str:
    # Longer than any backtick sequence in the input, including manual prompt overrides.
    length = max((len(s) for s in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, length + 1)
    return f"{fence}text\n{text}\n{fence}"


def _label(text: str) -> str:
    return re.sub(r"([\\`*_\[\]()#!|])", r"\\\1", escape(" ".join(text.split())))


def pack_markdown(pack: AssetPack) -> str:
    """No script excerpts, external links or model calls. Never a source for reimport."""
    items = [
        f"# 资产提示词包 · 第 {pack.version} 版",
        f"风格：{_label(pack.style)} · {len(pack.cards)} 张卡 · {len(pack.shots)} 镜 · {len(pack.pending)} 项身份待审 · {len(pack.conflicts)} 项连续性警告",
        f"规范剧本摘要：`{pack.review.source_sha256}`",
        "以下是生成建议，不是剧情事实。镜头引用依据正文行，不代表人物或物品必定可见。",
    ]
    if pack.pending or pack.conflicts or pack.warnings:
        items.append("## 待核对")
        for p in pack.pending:
            items.append(
                f"- `{p.left}` ↔ `{p.right}`：{p.reason}，依据行 {', '.join(map(str, p.evidence))}"
            )
        for c in pack.conflicts:
            items.append(f"- `{c.observation}`：{c.code}，第 {c.previous_line}、{c.source_line} 行")
        items.extend(f"- {_label(w)}" for w in pack.warnings)
    for card in pack.cards:
        items.append(f"## {_NAMES[card.kind]} · {_label(card.name)} · `{card.id}`")
        items.append(
            f"卡片版本 {card.revision} · {'锁定' if card.manual.locked else '未锁定'} · {_label(card.style)}"
        )
        if card.parent_id:
            items.append(f"身份参考：`{card.parent_id}`")
        if card.aliases:
            items.append("关联称谓：" + "、".join(map(_label, card.aliases)))
        items.append(
            "使用位置："
            + "；".join(
                dict.fromkeys(
                    f"第{u.episode}集 / 场{u.scene} / 行{u.source_line}" for u in card.uses
                )
            )
        )
        for t in card.traits:
            items.append(
                f"- {'原文字段' if t.basis == 'literal' else '规则归纳'} · 行{t.source_line} · {_LABELS[t.field]}：{_label(_STATES.get(t.value, t.value) if t.field == 'condition' else t.value)}"
            )
        if card.inherited_design:
            items.extend(["**沿用的人物人工设定**", _block(card.inherited_design)])
        if card.manual.design:
            items.extend(["**人工设定**", _block(card.manual.design)])
        for attr, title in (("tags", "标签式"), ("natural", "自然语言"), ("negative", "负向词")):
            origin = "人工覆盖" if getattr(card.manual, attr) else "规则组装"
            items.extend([f"**{title} · {origin}**", _block(getattr(card.prompts, attr))])
    items.extend(
        ["## 镜头引用", "| 集 | 场 | 镜头 ID | 正文 ID | 卡片 ID |\n|---|---|---|---|---|"]
    )
    items[-1] += "".join(
        f"\n| {s.episode} | {s.scene} | {s.shot_id} | {', '.join(map(str, s.line_ids))} | {', '.join(s.card_ids)} |"
        for s in pack.shots
    )
    return "\n\n".join(items) + "\n"
