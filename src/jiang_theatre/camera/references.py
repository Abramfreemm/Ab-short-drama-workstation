"""Read-only evidence for the camera report, not asset bindings for timed shots."""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterator

from jiang_theatre.asset_pack import AssetCard, AssetPack
from jiang_theatre.asset_pack.contracts import CardId, Usage
from jiang_theatre.assets import prop_mentions
from jiang_theatre.beats import BeatPlan
from jiang_theatre.beats.signals import mask_quotes
from jiang_theatre.camera.visibility import asserted, complete_prop, is_remote
from jiang_theatre.models import SourceLine
from jiang_theatre.provenance import digest
from jiang_theatre.timing import TimingPlan


def _consistent_basis(use: Usage, row: SourceLine) -> bool:
    if use.basis == "action":
        return row.kind == "action"
    if row.kind != "dialogue":
        return False
    if use.basis == "direction":
        return bool(row.emotion)
    return bool(row.speaker) and use.basis == ("voice" if row.voice == "vo" else "speaker")


def verify_pack(timing: TimingPlan, pack: AssetPack) -> None:
    """Check the exact historical join, including evidence outside the old shots."""
    beats = timing.beats
    if not beats.pack_digest or not beats.shots:
        raise ValueError("排时采用的节拍计划未关联资产包")
    if beats.pack_digest != pack.fingerprint():
        raise ValueError("资产包指纹与排时关联的版本不匹配")
    if (
        pack.source_map != beats.source_map
        or pack.source_lines != beats.source_lines
        or pack.review.source_sha256 != beats.source_sha256
        or pack.review.engine_version != beats.engine_version
        or pack.options != beats.options
        or pack.storyboard_digest != beats.storyboard_digest
    ):
        raise ValueError("资产包与节拍的来源、引擎、配置或原分镜摘要不一致")
    if timing.beat_digest != digest(beats.model_dump_json(exclude_none=True)):
        raise ValueError("排时关联的节拍计划指纹不符")

    # Also guard callers using unvalidated model_copy updates: a new digest alone
    # does not prove that the pack's ordered shots still cover its own usage records.
    AssetPack.model_validate(pack)
    BeatPlan.model_validate(beats)
    rows = {r.line_id: (u, r) for u in beats.units for r in u.lines}
    if len(beats.shots) != len(pack.shots):
        raise ValueError("资产包与原分镜的镜头数不一致")
    for old, link in zip(pack.shots, beats.shots, strict=True):
        if (
            old.shot_id != link.shot_id
            or old.line_ids != link.line_ids
            or old.card_ids != link.card_ids
            or any(
                i not in rows or (rows[i][0].episode, rows[i][0].scene) != (old.episode, old.scene)
                for i in old.line_ids
            )
        ):
            raise ValueError("资产包的原逐镜记录、卡片或正文集场归属不一致")

    scenes = {s.scene: s for s in beats.scenes}
    stops = sorted({s.source_line for s in beats.scenes} | {e.source_line for e in beats.episodes})
    stops.append(beats.source_lines + 1)
    body = set(beats.source_body_lines)
    seen = set()
    for card in pack.cards:
        for use in card.uses:
            scene = scenes.get(use.scene)
            if not scene or use.episode != scene.episode:
                raise ValueError("资产包引用了错误的集场")
            if use.basis == "scene":
                if use.source_line != scene.source_line or use.scene in seen:
                    raise ValueError("资产包的场头依据不一致")
                seen.add(use.scene)
            elif use.basis == "cast":
                # An unheaded scene may open with its cast list, rather than a body row.
                end = stops[bisect_right(stops, scene.source_line)]
                start = scene.source_line + int(scene.header != "开篇（无场次标头）")
                if not start <= use.source_line < end or use.source_line in body:
                    raise ValueError("资产包的出场表行与场次范围不一致")
            else:
                if use.line_id not in rows:
                    raise ValueError("资产包引用了未知正文 ID")
                unit, row = rows[use.line_id]
                owner = (unit.episode, unit.scene, row.source_line)
                if owner != (use.episode, use.scene, use.source_line) or not _consistent_basis(
                    use, row
                ):
                    raise ValueError("资产包与原正文的集场、规范行或依据类型不一致")
    if seen != scenes.keys():
        raise ValueError("资产包未覆盖原剧本全部场次")


def _prop_spans(text: str, cards: list[AssetCard]) -> dict[CardId, tuple[int, int]]:
    """Usage lost the observation offset. Only an unambiguous 1:1 word can recover it."""
    labels = {
        c.id: {name.casefold() for name in (c.name, *c.aliases)} for c in cards if c.kind == "prop"
    }
    if not labels:
        return {}
    owners = Counter(name for names in labels.values() for name in names)
    matches: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for name, start, end in prop_mentions(text):
        matches[name.casefold()].append((start, end))
    spans = {}
    for key, names in labels.items():
        words = names & matches.keys()
        if len(words) == 1:
            word = words.pop()
            if owners[word] == len(matches[word]) == 1:
                spans[key] = matches[word][0]
    return spans


def _name_pattern(labels: set[str]) -> re.Pattern[str]:
    # Even a cast-only name can prevent a false substring match; it cannot add a candidate.
    terms = []
    for name in sorted(labels, key=lambda n: (-len(n), n)):
        token = re.escape(name)
        if name.isascii():
            token = rf"(?<![A-Za-z0-9_]){token}(?![A-Za-z0-9_])"
        terms.append(token)
    return re.compile("|".join(terms))


def _mentions(
    text: str,
    visible: str,
    cards: list[AssetCard],
    identities: dict[CardId, AssetCard],
    pattern: re.Pattern[str],
) -> Iterator[tuple[CardId, tuple[int, int]]]:
    """Use the parent's reviewed names for looks; do not match a short name inside a longer one."""
    names: dict[str, set[CardId]] = defaultdict(set)
    by_person: dict[CardId, list[CardId]] = defaultdict(list)
    for card in cards:
        if card.kind in {"character", "look"}:
            person = identities[card.parent_id or card.id]
            by_person[person.id].append(card.id)
            for name in (person.name, *person.aliases):
                names[name].add(person.id)
    if names:
        for match in pattern.finditer(visible):
            owners = names.get(match[0])
            if owners and len(owners) == 1:
                for key in by_person[next(iter(owners))]:
                    yield key, match.span()
    # Count even excluded mentions when checking ambiguity: the pack has no word offsets.
    for key, (start, end) in _prop_spans(text, cards).items():
        if complete_prop(text, end) and text[start:end] == visible[start:end]:
            yield key, (start, end)


def reference_index(timing: TimingPlan, pack: AssetPack) -> dict[int, tuple[CardId, ...]]:
    """Return candidates for every T ID. Old shot IDs are used only in verify_pack."""
    verify_pack(timing, pack)
    cards = {c.id: c for c in pack.cards}
    scenes: dict[int, CardId] = {}
    groups: dict[tuple[int, str], list[AssetCard]] = defaultdict(list)
    labels: dict[int, set[str]] = defaultdict(set)
    for card in pack.cards:
        if card.kind == "character":
            for scene in {u.scene for u in card.uses}:
                labels[scene].update((card.name, *card.aliases))
        for use in card.uses:
            if use.basis == "scene":
                scenes[use.scene] = card.id
            elif use.line_id is not None and use.basis != "voice":
                # The verified line ID now uniquely identifies episode, scene and source row.
                groups[use.line_id, use.basis].append(card)

    # Parts are consecutive half-open intervals in the *whole* action. Tokenize once,
    # not once per slice: a split word is not evidence for either adjacent part.
    ends: dict[int, list[int]] = defaultdict(list)
    for piece in timing.iter_pieces():
        if (piece.line_id, "action") in groups:
            ends[piece.line_id].append(piece.span[1])

    speakers: dict[int, list[CardId]] = defaultdict(list)
    parts: dict[tuple[int, int], list[CardId]] = defaultdict(list)
    quotes: list[str] = []
    for unit in timing.beats.units:
        if unit.boundary == "scene_start":
            quotes.clear()
            pattern = _name_pattern(labels[unit.scene])
        for row in unit.lines:
            line_id = row.line_id
            if row.kind == "dialogue":
                quoted = bool(quotes)
                mask_quotes(row.text, quotes)  # quotes can continue onto a later action row
                if is_remote(row):
                    continue
                for card in groups.get((line_id, "speaker"), ()):
                    person = cards[card.parent_id or card.id]
                    if row.speaker in (person.name, *person.aliases):
                        speakers[line_id].append(card.id)
                if row.emotion and not quoted and (group := groups.get((line_id, "direction"))):
                    visible = asserted(row.emotion, [], direction=True)
                    mentions = _mentions(row.emotion, visible, group, cards, pattern)
                    parts[line_id, 1].extend(key for key, _ in mentions)
                continue
            visible = asserted(row.text, quotes, direction=True)
            if group := groups.get((line_id, "action")):
                stops = ends[line_id]
                for key, (start, end) in _mentions(row.text, visible, group, cards, pattern):
                    part = bisect_right(stops, start)
                    if end <= stops[part]:
                        parts[line_id, part + 1].append(key)

    index = {}
    for segment in timing.segments:
        for shot in segment.shots:
            ids = [scenes[segment.scene]]
            for piece in shot.pieces:
                ids.extend(speakers.get(piece.line_id, ()))
                ids.extend(parts.get((piece.line_id, piece.part), ()))
            index[shot.shot_id] = tuple(dict.fromkeys(ids))
    return index
