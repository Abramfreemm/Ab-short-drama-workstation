"""Build repeatable asset packs and replay explicit, version-bound edits."""

from __future__ import annotations

from collections import defaultdict
from typing import Literal

from jiang_theatre.asset_pack.cards import Draft, drafts_for, shot_references
from jiang_theatre.asset_pack.contracts import (
    AssetCard,
    AssetPack,
    Edit,
    EditSheet,
    Manual,
    Prompts,
    Trait,
)
from jiang_theatre.asset_pack.prompts import render_prompts
from jiang_theatre.continuity import ContinuityReport, ReviewSheet, analyze_continuity
from jiang_theatre.models import ContractModel, EngineOptions
from jiang_theatre.pipeline import generate
from jiang_theatre.provenance import Digest, SourceMap, digest


def _manual(previous: Manual, change: Edit | None) -> Manual:
    if change is None:
        return previous
    patch = change.model_dump(exclude_none=True, exclude={"clear", "card_id", "name"})
    patch.update({key: None for key in change.clear})
    updated = Manual.model_validate({**previous.model_dump(), **patch})
    if previous.locked and updated != previous and change.locked is not False:
        raise ValueError(f"{change.card_id} 已锁定，请显式设置 locked=false 后再改稿")
    return updated


def _visuals(traits: tuple[Trait, ...], card_id: str, warnings: list[str]) -> dict[str, str]:
    # Keep competing evidence in the card, never pick an arbitrary face or material.
    options: dict[str, dict[str, int]] = defaultdict(dict)
    for trait in traits:
        options[trait.field].setdefault(trait.value, trait.source_line)
    result = {}
    for key, values in options.items():
        if len(values) == 1:
            result[key] = next(iter(values))
        else:
            lines = ",".join(str(n) for n in list(values.values())[:8])
            warnings.append(f"{card_id} 的 {key} 有多项描述（行 {lines}），未自动选用，请核对")
    return result


def _render(
    draft: Draft,
    traits: tuple[Trait, ...],
    manual: Manual,
    style: str,
    parent: AssetCard | None,
    warnings: list[str],
) -> Prompts:
    visuals = _visuals(traits, draft.id, warnings)
    designs = [manual.design]
    if parent:
        visuals.update(_visuals(parent.traits, parent.id, warnings))
        designs.insert(0, parent.manual.design)
    tags, natural, negative = render_prompts(
        draft.kind,
        draft.name,
        visuals,
        style=style,
        additions=tuple(value for value in designs if value),
    )
    return Prompts(tags=tags, natural=natural, negative=negative)


def _revise(
    draft: Draft,
    style: str,
    parent: AssetCard | None,
    previous: AssetCard | None,
    change: Edit | None,
    warnings: list[str],
) -> AssetCard:
    traits = tuple(
        sorted(dict.fromkeys(draft.traits), key=lambda t: (t.source_line, t.field, t.value))
    )
    uses = tuple(sorted(dict.fromkeys(draft.uses), key=lambda u: (u.source_line, u.basis)))
    if previous and (
        previous.traits != traits
        or previous.uses != uses
        or previous.name != draft.name
        or previous.aliases != draft.aliases
        or previous.parent_id != draft.parent_id
    ):
        raise ValueError(f"{draft.id} 的依据已改变，不能沿用旧版修订")
    if change and change.name is not None and change.name != draft.name:
        raise ValueError(f"{draft.id} 的卡名与原件不符，卡名只用于核对")
    original = previous.manual if previous else Manual()
    manual = _manual(original, change)
    generated = _render(draft, traits, manual, style, parent, warnings)
    if previous and original.locked and manual.locked:
        if (
            generated != previous.generated
            or previous.style != style
            or (parent and previous.inherited_design != parent.manual.design)
        ):
            warnings.append(f"{draft.id} 已锁定，保留原风格和提示词，请复核与当前设计是否一致")
        return previous
    prompts = Prompts(
        tags=manual.tags or generated.tags,
        natural=manual.natural or generated.natural,
        negative=manual.negative or generated.negative,
    )
    card = AssetCard(
        id=draft.id,
        kind=draft.kind,
        name=draft.name,
        aliases=draft.aliases,
        parent_id=draft.parent_id,
        inherited_design=parent.manual.design if parent else None,
        traits=traits,
        uses=uses,
        style=style,
        manual=manual,
        generated=generated,
        prompts=prompts,
        revision=previous.revision if previous else 1,
    )
    if previous and card != previous:
        return card.model_copy(update={"revision": previous.revision + 1})
    return card


def build_asset_pack(
    text: str,
    *,
    source_map: SourceMap | None = None,
    review: ReviewSheet | None = None,
    continuity: ContinuityReport | None = None,
    options: EngineOptions | None = None,
    previous: AssetPack | None = None,
    edits: EditSheet | None = None,
    strict: bool = False,
) -> AssetPack:
    """Build from canonical text, never use editable JSON as a replacement for source evidence."""
    if edits is not None and (previous is None or edits.base_digest != previous.fingerprint()):
        raise ValueError("修订表与资产包不匹配，请从目标版本重新导出模板")
    if continuity is not None:
        if review is not None:
            raise ValueError("连续性报告和身份确认表只需提供一项")
        review = continuity.review
    if previous is not None and review is None:
        review = previous.review
    report = analyze_continuity(text, source_map=source_map, review=review)
    if continuity is not None and report != continuity:
        raise ValueError("连续性报告与当前剧本重建结果不一致")
    if previous is not None and previous.review != report.review:
        raise ValueError("身份决定已有变化，必须重新建包，不能移植旧锁定")
    if strict and (report.pending or report.conflicts):
        raise ValueError("身份关系未核对完或有连续性警告，严格模式不生成资产包")
    settings = options or (previous.options if previous else EngineOptions())
    if not report.scenes:
        raise ValueError("没有可用的正文场次，不生成空资产包")
    production = generate(text, settings, source_map=source_map)
    warnings: list[str] = []
    drafts = list(drafts_for(report, production.parse, warnings))
    old = {c.id: c for c in previous.cards} if previous else {}
    changes = {e.card_id: e for e in edits.edits} if edits else {}
    if previous and set(old) != {d.id for d in drafts}:
        raise ValueError("旧版资产卡集合与当前剧本不一致")
    if not changes.keys() <= old.keys():
        raise ValueError("修订表含不存在的卡片 ID")
    cards: dict[str, AssetCard] = {}
    for draft in drafts:
        parent = cards[draft.parent_id] if draft.parent_id else None
        cards[draft.id] = _revise(
            draft, settings.style, parent, old.get(draft.id), changes.get(draft.id), warnings
        )
    pack = AssetPack(
        kind="jiang-theatre-asset-pack",
        schema_version="1.0",
        version=previous.version + 1 if previous else 1,
        previous_digest=previous.fingerprint() if previous else None,
        source_lines=report.source_lines,
        source_map=source_map,
        review=report.review,
        pending=report.pending,
        conflicts=report.conflicts,
        style=settings.style,
        cards=tuple(cards.values()),
        shots=tuple(shot_references(drafts, production.storyboard)),
        storyboard_digest=digest(production.storyboard.model_dump_json(exclude_none=True)),
        options=settings,
        warnings=tuple(dict.fromkeys(warnings)),
    )
    if (
        previous
        and pack.model_copy(
            update={"version": previous.version, "previous_digest": previous.previous_digest}
        )
        == previous
    ):
        return previous
    return pack


class PromptChange(ContractModel):
    track: Literal["tags", "natural", "negative"]
    before: str
    after: str


class CardChange(ContractModel):
    card_id: str
    fields: tuple[str, ...]
    prompts: tuple[PromptChange, ...] = ()


class PackDiff(ContractModel):
    kind: Literal["jiang-theatre-pack-diff"] = "jiang-theatre-pack-diff"
    schema_version: Literal["1.0"] = "1.0"
    before: Digest
    after: Digest
    changed: tuple[CardChange, ...]
    changed_shots: tuple[int, ...]
    changed_settings: tuple[str, ...]


def compare_packs(before: AssetPack, after: AssetPack) -> PackDiff:
    if before.review != after.review:
        raise ValueError("剧本来源或身份决定不同，不能按卡片 ID 对照")
    old = {c.id: c for c in before.cards}
    new = {c.id: c for c in after.cards}
    changed = []
    for key in sorted(old.keys() | new.keys()):
        if key not in old or key not in new:
            changed.append(CardChange(card_id=key, fields=("added" if key in new else "removed",)))
        elif old[key] != new[key]:
            fields = tuple(
                name
                for name in AssetCard.model_fields
                if getattr(old[key], name) != getattr(new[key], name)
            )
            tracks: tuple[Literal["tags", "natural", "negative"], ...] = (
                "tags",
                "natural",
                "negative",
            )
            prompts = tuple(
                PromptChange(
                    track=k, before=getattr(old[key].prompts, k), after=getattr(new[key].prompts, k)
                )
                for k in tracks
                if getattr(old[key].prompts, k) != getattr(new[key].prompts, k)
            )
            changed.append(CardChange(card_id=key, fields=fields, prompts=prompts))
    a, b = ({s.shot_id: s for s in pack.shots} for pack in (before, after))
    shots = tuple(i for i in sorted(a.keys() | b.keys()) if a.get(i) != b.get(i))
    settings = tuple(
        k
        for k in EngineOptions.model_fields
        if getattr(before.options, k) != getattr(after.options, k)
    )
    return PackDiff(
        before=before.fingerprint(),
        after=after.fingerprint(),
        changed=tuple(changed),
        changed_shots=shots,
        changed_settings=settings,
    )
