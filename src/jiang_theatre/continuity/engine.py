"""Replay reviewed identities and per-scene evidence without touching the script or storage."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator
from itertools import groupby

from jiang_theatre.assets import Basis, Reference, prop_mentions
from jiang_theatre.continuity.contracts import (
    Attribute,
    Conflict,
    ContinuityReport,
    Fact,
    Identity,
    Observation,
    ReviewSheet,
    SceneUse,
    apply_fact,
)
from jiang_theatre.continuity.hints import explicit_pairs, space_variant
from jiang_theatre.continuity.links import Entry, Links, suggestions
from jiang_theatre.continuity.signals import character_signals, prop_signals
from jiang_theatre.models import ENGINE_VERSION, ParseResult, Scene, SourceLine
from jiang_theatre.parser import cast_names, parse_script
from jiang_theatre.provenance import SourceMap, digest
from jiang_theatre.text import validate_script_text


def _spaces(scenes: tuple[Scene, ...]) -> Iterator[SceneUse]:
    spaces: dict[tuple[str, bool | None, int], str] = {}
    versions: dict[str, dict[tuple[str, str | None], str]] = defaultdict(dict)
    for scene in scenes:
        location, weather, evidence = space_variant(scene)
        unknown = scene.number if location == "未标注场景" else 0
        key = (location.casefold(), scene.interior, unknown)
        space_id = spaces.setdefault(key, f"s{len(spaces) + 1}")
        variants = versions[space_id]
        variant = variants.setdefault(
            (scene.time_of_day, weather), f"{space_id}.v{len(variants) + 1}"
        )
        yield SceneUse(
            scene=scene.number,
            episode=scene.episode,
            source_line=scene.source_line,
            space_id=space_id,
            variant_id=variant,
            location=location,
            interior=scene.interior,
            time_of_day=scene.time_of_day,
            weather=weather,
            weather_line=evidence,
        )


def _reference(scene: Scene, line: SourceLine, basis: Basis) -> Reference:
    return Reference(
        episode=scene.episode,
        scene=scene.number,
        source_line=line.source_line,
        line_id=line.line_id,
        basis=basis,
    )


def _local_entries(
    scene: Scene, cast_rows: list[tuple[int, tuple[str, ...]]], names: tuple[str, ...]
) -> list[Entry]:
    people = {name: Entry(f"c{scene.number}.{i}", name) for i, name in enumerate(scene.cast, 1)}

    # A previous speaker can reappear silently. Add a local observation only if an
    # action actually supplies a state signal; a name in dialogue is not a presence.
    def person_entry(name: str) -> Entry:
        if name not in people:
            people[name] = Entry(f"c{scene.number}.{len(people) + 1}", name)
        return people[name]

    props: list[Entry] = []
    for number, listed in cast_rows:
        for name in listed:
            people[name].refs.append(
                Reference(
                    episode=scene.episode, scene=scene.number, source_line=number, basis="cast"
                )
            )
    for line in scene.lines:
        if line.speaker:
            people[line.speaker].refs.append(_reference(scene, line, "speaker"))
        parts: tuple[tuple[Basis, str], ...] = (
            ("direction", line.emotion or ""),
            (line.kind, line.text),
        )
        ordinal = 0
        for basis, text in parts:
            if not text:
                continue
            ref = _reference(scene, line, basis)
            actor = line.speaker if basis == "direction" else None
            if basis != "dialogue":
                for person, field, value in character_signals(text, names, actor):
                    person_entry(person).refs.append(ref)
                    people[person].changes.append(
                        Fact(field=field, value=value, source_line=line.source_line)
                    )
            for name, start, end in prop_mentions(text):
                ordinal += 1
                item = Entry(f"p{line.source_line}.{ordinal}", name, [ref], (start, end))
                props.append(item)
                if basis == "dialogue":
                    continue
                for key, target, sender in prop_signals(text, start, end, names, actor):
                    if key == "holder":
                        person_entry(target).refs.append(ref)
                        if sender:
                            person_entry(sender).refs.append(ref)
                        target = people[target].id
                    item.changes.append(
                        Fact(
                            field=key,
                            value=target,
                            sender=people[sender].id if sender else None,
                            source_line=line.source_line,
                        )
                    )
    for entry in people.values():
        entry.refs = sorted(dict.fromkeys(entry.refs), key=lambda r: r.source_line)
    return [*people.values(), *props]


def _collect(source: str, parsed: ParseResult) -> list[Entry]:
    raw = source.split("\n")
    ignored = {row.source_line for row in parsed.ignored}
    result: list[Entry] = []
    known = tuple(c.name for c in parsed.characters)
    for index, scene in enumerate(parsed.scenes):
        end = (
            parsed.scenes[index + 1].source_line if index + 1 < len(parsed.scenes) else len(raw) + 1
        )
        casts = [
            (n, names)
            for n in range(scene.source_line, end)
            if n not in ignored and (names := cast_names(raw[n - 1]))
        ]
        result.extend(_local_entries(scene, casts, known))
    return result


def _bilingual_pairs(parsed: ParseResult) -> Iterator[tuple[str, str, int, int]]:
    for scene in parsed.scenes:
        previous: SourceLine | None = None
        for line in scene.lines:
            if (
                previous
                and previous.speaker
                and line.speaker
                and line.source_line - previous.source_line <= 2
                and re.search(r"[\u3400-\u9fff]", previous.speaker)
                and line.speaker.isascii()
                and line.speaker.isupper()
                and re.search(r"[\u3400-\u9fff]", previous.text)
                and line.text.isascii()
            ):
                yield previous.speaker, line.speaker, previous.source_line, line.source_line
            previous = line


def _resolve(fact: Fact, links: Links) -> Fact:
    if fact.field != "holder":
        return fact
    return Fact(
        field="holder",
        value=links.owner[fact.value],
        source_line=fact.source_line,
        sender=links.owner[fact.sender] if fact.sender else None,
    )


def _track(entries: list[Entry], links: Links, conflicts: list[Conflict]) -> Identity:
    is_person = entries[0].id.startswith("c")
    state: dict[Attribute, Fact] = {}
    observations = []
    for _, group in groupby(entries, key=lambda e: str(e.refs[0].scene) if is_person else e.id):
        rows = list(group)
        incoming = tuple(state.values())
        changes = {entry.id: tuple(_resolve(f, links) for f in entry.changes) for entry in rows}
        if (
            not is_person
            and rows[0].refs[0].basis != "dialogue"
            and (condition := state.get("condition"))
            and condition.value == "consumed"
        ):
            conflicts.append(
                Conflict(
                    code="use_after_consumption",
                    observation=rows[0].id,
                    source_line=rows[0].first,
                    previous_line=condition.source_line,
                )
            )
        for change in sorted(
            (f for facts in changes.values() for f in facts), key=lambda f: f.source_line
        ):
            if change.sender:
                previous = state.get("holder")
                if change.sender == change.value:
                    conflicts.append(
                        Conflict(
                            code="self_transfer",
                            observation=rows[0].id,
                            source_line=change.source_line,
                            previous_line=change.source_line,
                        )
                    )
                if previous and previous.value != change.sender:
                    conflicts.append(
                        Conflict(
                            code="holder_mismatch",
                            observation=rows[0].id,
                            source_line=change.source_line,
                            previous_line=previous.source_line,
                        )
                    )
            apply_fact(state, change)
        for row in rows:
            observations.append(
                Observation(
                    id=row.id,
                    name=row.name,
                    references=tuple(row.refs),
                    span=row.span,
                    incoming=incoming,
                    changes=changes[row.id],
                    outgoing=tuple(state.values()),
                )
            )
    return Identity(
        id=entries[0].id,
        category="character" if is_person else "prop",
        names=tuple(dict.fromkeys(row.name for row in entries)),
        observations=tuple(observations),
    )


def analyze_continuity(
    text: str, *, source_map: SourceMap | None = None, review: ReviewSheet | None = None
) -> ContinuityReport:
    """Analyze one script in its original order. Never infer approval from a matching label."""
    source = validate_script_text(text)
    if not source.strip():
        raise ValueError("剧本为空，无法检查连续性")
    parsed = parse_script(source, source_map=source_map)
    mapping_hash = digest(source_map.model_dump_json(exclude_none=True)) if source_map else None
    if review and (
        review.source_sha256 != parsed.source_sha256
        or review.mapping_sha256 != mapping_hash
        or review.engine_version != ENGINE_VERSION
    ):
        raise ValueError("确认表与当前剧本、来源或引擎版本不一致，请重新生成确认表")
    entries = _collect(source, parsed)
    decisions = review.decisions if review else ()
    links = Links((item.id for item in entries), decisions)
    excluded = {row.source_line for row in parsed.ignored if row.reason != "metadata"}
    aliases = [
        (a, b, n)
        for n, line in enumerate(source.split("\n"), 1)
        if n not in excluded
        for a, b in explicit_pairs(line)
    ]
    pending = suggestions(entries, aliases, list(_bilingual_pairs(parsed)), links)
    groups: dict[str, list[Entry]] = defaultdict(list)
    for entry in entries:
        groups[links.owner[entry.id]].append(entry)
    conflicts: list[Conflict] = []
    identities = tuple(_track(items, links, conflicts) for items in groups.values())
    confirmed = ReviewSheet(
        kind="jiang-theatre-identity-review",
        schema_version="1.0",
        engine_version=ENGINE_VERSION,
        source_sha256=parsed.source_sha256,
        mapping_sha256=mapping_hash,
        decisions=tuple(
            sorted((d for d in decisions if d.decision != "pending"), key=lambda d: d.key)
        ),
    )
    return ContinuityReport(
        kind="jiang-theatre-continuity",
        schema_version="1.0",
        source_lines=parsed.stats.source_lines,
        source_map=source_map,
        review=confirmed,
        identities=identities,
        scenes=tuple(_spaces(parsed.scenes)),
        pending=pending,
        conflicts=tuple(conflicts),
    )
