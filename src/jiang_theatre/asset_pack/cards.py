"""Project observed events onto reference cards at the line where they become effective."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import groupby
from typing import cast

from jiang_theatre.asset_pack.contracts import CardKind, ShotAssets, Trait, TraitKey, Usage
from jiang_theatre.asset_pack.details import character_details, prop_details, scene_details
from jiang_theatre.assets import Reference
from jiang_theatre.continuity.contracts import ContinuityReport, Fact, Identity
from jiang_theatre.models import ParseResult, Scene, SourceLine, Storyboard


@dataclass
class Draft:
    id: str
    kind: CardKind
    name: str
    aliases: tuple[str, ...] = ()
    parent_id: str | None = None
    traits: list[Trait] = field(default_factory=list)
    uses: list[Usage] = field(default_factory=list)

    def add_details(self, values: dict[str, str], line: SourceLine, text: str) -> None:
        for key, value in values.items():
            if value not in text:
                raise ValueError("原文属性必须能在对应行中定位")
            self.traits.append(
                Trait(
                    field=cast(TraitKey, key),
                    value=value,
                    basis="literal",
                    source_line=line.source_line,
                )
            )


def _usage(ref: Reference, line: SourceLine | None) -> Usage:
    basis = ref.basis
    if basis == "dialogue":
        raise ValueError("仅对白提及的道具不能生成画面引用")
    return Usage(
        episode=ref.episode,
        scene=ref.scene,
        source_line=ref.source_line,
        line_id=ref.line_id,
        basis="voice" if line and line.voice == "vo" and basis == "speaker" else basis,
    )


def _trait(fact: Fact, lines: dict[int, SourceLine]) -> Trait:
    line = lines[fact.source_line]
    evidence = line.emotion if line.kind == "dialogue" else line.text
    return Trait(
        field=cast(TraitKey, fact.field),
        value=fact.value,
        source_line=fact.source_line,
        basis="literal" if fact.value in (evidence or "") else "rule",
    )


_VISIBLE_VERB = re.compile(
    r"^(?:缓缓|突然|随手|轻轻|猛地)?(?:摔碎|摔坏|砸碎|撕毁|修好|修复|喝光|拿起|拿着|取出|掏出|走进|走向|站在|坐在|跪在|推门|转身|抬头|低头|望向|看向|接过|递给|将|把)"
)


def _visible_actor(text: str, name: str) -> bool:
    # A person can act without a state change, e.g. “周衍摔碎手机”. Never
    # turn a title in dialogue, a quoted statement or a cast list into an action.
    if re.search(r"[“”「」\"？?]|如果|假如|假设|想象|梦见|计划|打算|准备|并未|没有|可能", text):
        return False
    for clause in re.split(r"[。；;，,！!]", text):
        body = clause.strip(" （）()△▲")
        if body.startswith(name) and _VISIBLE_VERB.match(body[len(name) :].lstrip()):
            return True
    return False


def _characters(
    person: Identity, scenes: dict[int, Scene], lines: dict[int, SourceLine]
) -> Iterator[Draft]:
    base = Draft(f"character.{person.id}", "character", person.names[0], person.names[1:])
    looks: dict[tuple[tuple[str, str], ...], Draft] = {}
    for no, group in groupby(person.observations, key=lambda o: o.references[0].scene):
        observations = list(group)
        scene = scenes[no]
        start_use = len(base.uses)
        # Search only this scene's local names, never another person's identical label elsewhere.
        for obs in observations:
            for line in scene.lines:
                if line.kind == "action":
                    if obs.name not in line.text:
                        continue
                    text = line.text
                elif line.speaker == obs.name and line.emotion:
                    text = line.emotion
                else:
                    continue
                values = character_details(text, obs.name, speaker=line.kind == "dialogue")
                if values or (line.kind == "action" and _visible_actor(text, obs.name)):
                    base.add_details(values, line, text)
                    base.uses.append(
                        Usage(
                            episode=scene.episode,
                            scene=no,
                            source_line=line.source_line,
                            line_id=line.line_id,
                            basis="action" if line.kind == "action" else "direction",
                        )
                    )
        local = [
            _usage(ref, lines.get(ref.source_line))
            for obs in observations
            for ref in obs.references
        ]
        base.uses.extend(local)
        relevant = sorted(set(base.uses[start_use:]), key=lambda u: (u.source_line, u.basis))
        state = {f.field: f for f in observations[0].incoming}
        changes = sorted((f for o in observations for f in o.changes), key=lambda f: f.source_line)
        pointer = 0
        for use in relevant:
            # A cast list is not a wardrobe event, nor proof of visibility in every shot.
            if use.basis in {"cast", "voice"}:
                continue
            while pointer < len(changes) and changes[pointer].source_line <= use.source_line:
                change = changes[pointer]
                state[change.field] = change
                pointer += 1
            if not state:
                continue
            key = tuple(sorted((f.field, f.value) for f in state.values()))
            if key not in looks:
                looks[key] = Draft(
                    f"look.{person.id}.v{len(looks) + 1}", "look", base.name, parent_id=base.id
                )
            look = looks[key]
            look.uses.append(use)
            look.traits.extend(_trait(fact, lines) for fact in state.values())
    yield base
    yield from looks.values()


_NONVISUAL = re.compile(
    r"没有|没拿|未曾|并未|并无|并非|从未|不会|不曾|不见|不存在|未拿|未带|未取|没带|打算|准备|计划|想起|想象|如果|假如|假设|可能|梦见|提到|谈起|谈论|说起|[？?]"
)


def _uncertain(text: str, start: int, end: int) -> bool:
    left = text[max(0, start - 256) : start]
    right = text[end : end + 256]
    before = re.split(r"[。；;！!，,]", left)[-1]
    after = re.split(r"[。；;！!，,]", right, maxsplit=1)[0]
    return bool(
        _NONVISUAL.search(before + after)
        or re.search(r"如果|假如|假设|计划|梦见|想象", re.split(r"[。；;！!]", left)[-1])
        or (text[start:end] == "手机" and after.startswith(("壳", "号", "铃声", "壁纸")))
        or re.search(r"[“「『\"]", before)
        or re.search(r"[”」』\"]", after)
    )


def _props(item: Identity, lines: dict[int, SourceLine], warnings: list[str]) -> Iterator[Draft]:
    versions: dict[str, Draft] = {}
    for obs in item.observations:
        ref = obs.references[0]
        if ref.basis == "dialogue":
            warnings.append(f"{obs.id} 第{ref.source_line}行仅为对白提及，未绑定画面")
            continue
        line = lines[ref.source_line]
        content = line.text if ref.basis == "action" else line.emotion or ""
        if obs.span is None:
            raise ValueError("道具缺少来源词位")
        start, end = obs.span
        if content[start:end].casefold() != obs.name.casefold():
            raise ValueError("道具词位与剧本不一致")
        if _uncertain(content, start, end):
            warnings.append(f"{obs.id} 第{ref.source_line}行出镜依据不明确，未自动绑定")
            continue
        condition = next((f for f in obs.outgoing if f.field == "condition"), None)
        # A consumed object has no post-action visual. At the consumption line only,
        # use the preceding state rather than inventing a new intact asset afterwards.
        if condition and condition.value == "consumed":
            if any(f.field == "condition" and f.value == "consumed" for f in obs.incoming):
                warnings.append(f"{obs.id} 第{ref.source_line}行道具已耗尽，等待复核")
                continue
            condition = next((f for f in obs.incoming if f.field == "condition"), None)
        state = condition.value if condition else "unspecified"
        if state not in versions:
            versions[state] = Draft(
                f"prop.{item.id}.v{len(versions) + 1}", "prop", item.names[0], item.names[1:]
            )
        card = versions[state]
        card.uses.append(_usage(ref, line))
        if condition:
            card.traits.append(_trait(condition, lines))
        card.add_details(prop_details(content, start, end), line, content)
    # Stable physical features are shared by the different states of a reviewed item.
    fixed: dict[tuple[str, str], Trait] = {}
    for version in versions.values():
        for trait in version.traits:
            if trait.field in {"material", "size", "shape", "color"}:
                fixed.setdefault((trait.field, trait.value), trait)
    for card in versions.values():
        card.traits.extend(fixed.values())
        yield card


_TIME_MARKER = re.compile(
    r"(?:^|[\s:：·,，、/（(\-—–])(?:[内外雨雪]?[日夜晨晚][内外]?|清晨|早上|早晨|黎明|破晓|拂晓|正午|午后|深夜|午夜|白天|凌晨|黄昏|傍晚|日落|晚上|DAY|NIGHT|DAWN|DUSK)(?=$|[\s·,，、/（()）\-—–])",
    re.I,
)


def _scenes(report: ContinuityReport, scenes: dict[int, Scene]) -> Iterator[Draft]:
    variants: dict[str, Draft] = {}
    for use in report.scenes:
        scene = scenes[use.scene]
        name = use.location if use.location != "未标注场景" else "场景"
        card = variants.setdefault(use.variant_id, Draft("scene." + use.variant_id, "scene", name))
        card.uses.append(
            Usage(episode=use.episode, scene=use.scene, source_line=use.source_line, basis="scene")
        )
        if use.location != "未标注场景":
            card.traits.append(
                Trait(
                    field="location",
                    value=use.location,
                    source_line=use.source_line,
                    basis="literal" if use.location in scene.header else "rule",
                )
            )
        if _TIME_MARKER.search(scene.header):
            card.traits.append(
                Trait(
                    field="time", value=use.time_of_day, basis="rule", source_line=use.source_line
                )
            )
        if use.interior is not None:
            card.traits.append(
                Trait(
                    field="interior",
                    value="内景" if use.interior else "外景",
                    basis="rule",
                    source_line=use.source_line,
                )
            )
        if use.weather and use.weather_line:
            card.traits.append(
                Trait(
                    field="weather", value=use.weather, basis="rule", source_line=use.weather_line
                )
            )
        for line in scene.lines:
            if line.kind == "action":
                card.add_details(scene_details(line.text), line, line.text)
    # A fixed spatial anchor can be reused across weather and time variants of
    # the same space. Keep every source and let conflicting descriptions go to review.
    anchors: dict[str, dict[tuple[str, str], Trait]] = defaultdict(dict)
    for key, card in variants.items():
        for trait in card.traits:
            if trait.field in {"layout", "furniture"}:
                anchors[key.split(".")[0]].setdefault((trait.field, trait.value), trait)
    for key, card in variants.items():
        card.traits.extend(anchors[key.split(".")[0]].values())
        yield card


def drafts_for(
    report: ContinuityReport, parsed: ParseResult, warnings: list[str]
) -> Iterator[Draft]:
    scenes = {s.number: s for s in parsed.scenes}
    lines = {line.source_line: line for scene in parsed.scenes for line in scene.lines}
    for identity in report.identities:
        if identity.category == "character":
            yield from _characters(identity, scenes, lines)
        else:
            yield from _props(identity, lines, warnings)
    yield from _scenes(report, scenes)


def shot_references(drafts: list[Draft], board: Storyboard) -> Iterator[ShotAssets]:
    scenes: dict[int, str] = {}
    links: dict[int, list[str]] = defaultdict(list)
    for card in drafts:
        for use in card.uses:
            if card.kind == "scene":
                scenes[use.scene] = card.id
            elif use.line_id is not None and use.basis != "voice":
                links[use.line_id].append(card.id)
    for segment in board.segments:
        for shot in segment.shots:
            ids = [scenes[segment.scene]]
            for line_id in shot.line_ids:
                ids.extend(links[line_id])
            yield ShotAssets(
                episode=segment.episode,
                scene=segment.scene,
                shot_id=shot.shot_id,
                line_ids=shot.line_ids,
                card_ids=tuple(dict.fromkeys(ids)),
            )
