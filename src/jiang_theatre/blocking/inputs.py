"""Resolve source-only cast declarations and optional reviewed names, never old shot numbers."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from jiang_theatre.asset_pack import AssetPack
from jiang_theatre.beats.signals import mask_quotes
from jiang_theatre.blocking.contracts import CastLine
from jiang_theatre.camera import CameraPlan, reference_index
from jiang_theatre.camera.cues import _actors
from jiang_theatre.camera.visibility import asserted, is_remote
from jiang_theatre.parser import cast_names, parse_script
from jiang_theatre.provenance import SourceMap
from jiang_theatre.text import validate_script_text


def cast_from_source(
    camera: CameraPlan, text: str, mapping: SourceMap | None
) -> tuple[CastLine, ...]:
    """3A omits cast declarations. Never turn future dialogue into a first-frame appearance."""
    source = validate_script_text(text)
    camera.timing.verify_source(source, source_map=mapping)
    parsed = parse_script(source, source_map=mapping)
    ignored = {r.source_line for r in parsed.ignored}
    raw = source.split("\n")
    body = set(camera.timing.beats.source_body_lines)
    result = []
    for i, scene in enumerate(parsed.scenes):
        end = parsed.scenes[i + 1].source_line if i + 1 < len(parsed.scenes) else len(raw) + 1
        for number in range(scene.source_line, end):
            if number in body or number in ignored:
                continue
            names = cast_names(raw[number - 1])
            if names:
                result.append(CastLine(scene=scene.number, source_line=number, names=names))
    return tuple(result)


@dataclass(slots=True)
class Roster:
    names: dict[int, tuple[str, ...]]
    people: dict[tuple[int, str], tuple[str, str]]
    objects: dict[tuple[int, int, str], str]

    def resolve(self, scene: int, name: str) -> str:
        entry = self.people.get((scene, name))
        return entry[0] if entry else name

    def card(self, scene: int, name: str) -> str | None:
        entry = self.people.get((scene, name))
        return entry[1] if entry else None


_SUBJECT = re.compile(
    r"(?:^|[。，,;；(（【\[!！?？])\s*(?:此时|这时|只见|忽然|突然|随后|接着)?\s*$"
)
_VISIBLE = re.compile(
    r"\s*(?:身穿|穿着|换上|停住|愣住|沉默|一怔|转身|抬头|低头|脸色|微笑|大笑|哭泣|点头|摇头|站|坐|走|跑|跪|躺|蹲|拿|看|望|递|离开|从|推门|起身|放下|猛地|缓缓|向|朝|在|正|已经|仍然|\b(?:smiles?|nods?|waits?|wears?)\b)",
    re.I,
)


def action_subjects(camera: CameraPlan, registry: Roster) -> dict[tuple[int, int], tuple[str, ...]]:
    # A person's own visible action can establish them even when it isn't a spatial
    # verb (e.g. changing clothes). A name in a photograph or gaze object cannot.
    result: dict[tuple[int, int], tuple[str, ...]] = {}
    ends: dict[int, list[int]] = defaultdict(list)
    for piece in camera.timing.iter_pieces():
        ends[piece.line_id].append(piece.span[1])
    quotes: list[str] = []
    vocab: dict[str, set[str]] = defaultdict(set)
    for unit in camera.timing.beats.units:
        if unit.boundary == "scene_start":
            quotes.clear()
            vocab.clear()
            for label in registry.names[unit.scene]:
                vocab[label[0]].add(label)
        for row in unit.lines:
            if row.kind != "action":
                mask_quotes(row.text, quotes)
                continue
            clean = asserted(row.text, quotes, direction=True)
            part = 0
            stops = ends[row.line_id]
            found: dict[int, dict[str, None]] = defaultdict(dict)
            for a, b, _ in _actors(clean, vocab):
                while stops[part] <= a:
                    part += 1
                if (
                    b <= stops[part]
                    and _SUBJECT.search(clean[max(0, a - 20) : a])
                    and _VISIBLE.match(clean, b, stops[part])
                ):
                    found[part + 1][row.text[a:b]] = None
            for n, labels in found.items():
                result[row.line_id, n] = tuple(labels)
    return result


def roster(camera: CameraPlan, cast: tuple[CastLine, ...], pack: AssetPack | None) -> Roster:
    beats = camera.timing.beats
    vocab: dict[int, dict[str, None]] = {s.scene: {} for s in beats.scenes}
    body = set(beats.source_body_lines)
    previous = 0
    for row in cast:
        if row.scene not in vocab or row.source_line in body or row.source_line <= previous:
            raise ValueError("出场表次序、正文位置或场次有误")
        head = beats.scenes[row.scene - 1]
        stop = (
            beats.scenes[row.scene].source_line
            if row.scene < len(beats.scenes)
            else beats.source_lines + 1
        )
        if (
            not head.source_line + int(head.header != "开篇（无场次标头）")
            <= row.source_line
            < stop
        ):
            raise ValueError("出场表与场头区间不符")
        previous = row.source_line
        vocab[row.scene].update(dict.fromkeys(row.names))
    for unit in beats.units:
        for line in unit.lines:
            if line.speaker and not is_remote(line):
                vocab[unit.scene][line.speaker] = None
    people = {}
    objects = {}
    if pack:
        refs = reference_index(camera.timing, pack)
        identities: dict[tuple[int, str], set[tuple[str, str]]] = defaultdict(set)
        props: dict[tuple[int, int, str], set[str]] = defaultdict(set)
        by_line: dict[int, list[tuple[int, int]]] = defaultdict(list)
        for slot in camera.timing.shots:
            for piece in slot.pieces:
                by_line[piece.line_id].append((slot.shot_id, piece.part))
        for card in pack.cards:
            if card.kind == "character":
                for scene in dict.fromkeys(u.scene for u in card.uses if u.basis != "voice"):
                    for name in (card.name, *card.aliases):
                        identities[scene, name].add((card.name, card.id))
                        if len(name) <= 40:
                            vocab[scene][name] = None
            if card.kind == "prop":
                for use in card.uses:
                    if use.line_id is None:
                        continue
                    for key, part in by_line[use.line_id]:
                        if card.id not in refs[key] or (use.basis == "direction" and part != 1):
                            continue
                        for label in (card.name, *card.aliases):
                            props[key, use.line_id, label.casefold()].add(card.id)
        people = {k: next(iter(v)) for k, v in identities.items() if len(v) == 1}
        objects = {k: next(iter(v)) for k, v in props.items() if len(v) == 1}
    if any(len(group) > 256 for group in vocab.values()):
        raise ValueError("单场姓名候选过多，请按场检查后再规划")
    return Roster({k: tuple(v) for k, v in vocab.items()}, people, objects)
