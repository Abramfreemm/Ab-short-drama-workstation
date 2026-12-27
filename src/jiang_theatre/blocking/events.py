"""Literal stage directions, in source order, indexed by the original 3B clock."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from heapq import merge
from itertools import chain, groupby, pairwise
from typing import Literal, Self, cast

from pydantic import Field, StrictStr, model_validator

from jiang_theatre.beats.signals import mask_quotes
from jiang_theatre.camera import CameraPlan
from jiang_theatre.camera.cues import _actors, _props
from jiang_theatre.camera.visibility import asserted, is_remote
from jiang_theatre.models import ContractModel, SourceLine
from jiang_theatre.provenance import Positive
from jiang_theatre.timing.contracts import Offset

EventKind = Literal[
    "enter", "exit", "move", "pose", "gaze", "turn", "take", "give", "place", "damage", "show"
]
_Field = Literal["emotion", "text"]
_POSES = {"站立", "坐姿", "跪姿", "躺姿", "蹲姿"}


class StageEvent(ContractModel):
    kind: EventKind
    actor: StrictStr | None = None
    target: StrictStr | None = None
    prop: StrictStr | None = None
    field: _Field
    line_id: Positive
    source_line: Positive
    part: Positive
    span: tuple[Offset, Positive]
    excerpt: str = Field(strict=True, min_length=1, max_length=256)

    @model_validator(mode="after")
    def check_evidence(self) -> Self:
        if self.span[1] - self.span[0] != len(self.excerpt):
            raise ValueError("动作摘录与原文区间长度不符")
        if self.field == "emotion" and self.part != 1:
            raise ValueError("表演括注仅属于首片")
        if self.kind == "pose" and self.target not in _POSES:
            raise ValueError("未识别的姿态")
        return self


# One match per verb, not one per substring (e.g. 站起身, 转身面向, walks out).
_VERBS: dict[EventKind, str] = {
    "enter": r"[推破夺]门而入|[走跑冲闯迈踏步跨][进入]|入场|进场|进门|进屋|进入|入镜|"
    r"\b(?:enters?|comes? in|(?:walk|step|rush|run)s? (?:in|into))\b",
    "exit": r"[推夺破]门而出|[走跑冲迈踏跨]出|退出|退场|离场|离开(?!的)|离去|出门|走远|出画|出镜头|"
    r"\b(?:exits?|leaves?|(?:walk|step|rush|run)s? (?:out|away))\b",
    "move": r"[走跑冲移退赶奔挪跨][向到至近]|来到|靠近|接近|逼近|靠到|站到|移步|走来|走去|走过|走开|"
    r"穿过|追上|追赶|追逐|奔跑|后退|退后|前进|上前|移动|挪动|快步走|(?<=[左右前后])走|"
    r"\b(?:walks?|runs?|moves?|steps?|rushes?|approaches?|chases?)\b",
    "pose": r"站起(?:身来?|来)?|站在|站着|站立|站定|起身|起立|坐下|坐在|坐到|坐着|落座|入座|瘫坐在?|"
    r"跪(?:下|在|地|着|倒)?|下跪|躺(?:下|在|着|倒)?|平躺|蹲(?:下|在|着|身)?|"
    r"\b(?:stands?(?: up)?|rises?|gets? up|sits?(?: down)?|kneels?(?: down)?|lies? down|squats?|crouches?)\b",
    "gaze": r"看向|望向|看着|望着|看见|看去|望去|注视|凝视|凝望|盯着|盯住|直视|目光落在|视线落在|仰望|俯视|"
    r"\b(?:(?:look|gaze|stare)s? (?:at|towards?)|watches?|sees?)\b",
    "turn": r"转(?:过)?身(?:来|面向|朝向|背对着?)?|转向|转头|回头|回身|面向|面对|朝向|背对着?|背向|[左右]转|"
    r"\b(?:turns?(?: around)?|faces?|back to)\b",
    "take": r"拿起|拿着|拿走|拿过|接过|接住|收下|取出|取下|取回|掏出|捡起|拾起|抓住|握住|握着|握紧|攥紧|攥着|手持|摘下|"
    r"\b(?:picks? up|takes?|grabs?|holds?|receives?)\b",
    "give": r"转交给|归还给|递给|交给|传给|送给|还给|塞给|递到|递向|递出|递上|"
    r"\b(?:gives?|hands?(?: over)?|passes?)\b",
    "place": r"放在|放到|放回|放下|放入|放进|搁在|搁到|搁下|摆到|扔在|扔到|扔下|丢下|推上桌|"
    r"\b(?:places?|puts?(?: down)?|sets? down|drops?)\b",
    "damage": r"摔碎|摔坏|打碎|砸碎|砸坏|撕碎|撕毁|撕破|折断|弄坏|毁坏|损坏|烧毁|"
    r"\b(?:smash(?:es)?|breaks?|tears?(?: up)?|destroys?|shreds?)\b",
    "show": r"出示|展示|亮出|举起|举着|摊开|展开|摆在|放着|摆着|\b(?:shows?|displays?|reveals?)\b",
}
_VERB = re.compile("|".join(f"(?P<{kind}>{rule})" for kind, rule in _VERBS.items()), re.I)
_ANCHOR = re.compile(
    r"门口|门边|门前|门外|入口|出口|桌面|桌上|桌边|桌旁|桌前|窗边|窗前|窗旁|窗台|[左右][侧边方]|[前后]方|"
    r"中央|中间|栏杆|岸边|路口|镜头|背面|沙发|床边|床上|椅子?|地上|地面|(?<=[朝向往])[左右前后]|"
    r"\b(?:door(?:way)?|window|table|desk|left|right|cent(?:er|re)|front|back|camera|chair|floor|railing|shore)\b",
    re.I,
)
_EXTRA = re.compile(r"\b(?:document|file|contract|photo|report)\b", re.I)
_CUT = re.compile(r"[，,。！？?!；;\r\n]+|\.(?=\s|$)|\Z")
_TRIM = " \t　（(【[）)】]"
_OBJECT_MARKER = re.compile(
    r"(?:[对从向往朝给和与跟帮替问让叫把将找等看]|面对|盯住|身旁|\b(?:to|at|for|from|with))\s*$",
    re.I,
)
_IMPLICIT = re.compile(
    r"^(?:把|将|再|又|并|却|便|随|正|向|朝|往|从|对|手里|手中|双手|[左右]手|手持|抬头|低头|接着|然后|"
    r"突然|忽然|缓缓|慢慢|轻轻|轻声|猛地|迅速|用力|狠狠|小心|快步|一边|终于|紧|后|\b(?:and|then|slowly|quickly)\b)",
    re.I,
)
_PLURAL = re.compile(
    r"(?:另(?:外)?一?|[两二三四五六七八九十多几数]|[2-9]|\d\d)[部台份张个瓶杯只把枚封支本]|\b(?:two|another|both)\b",
    re.I,
)
_NEXT_OBJECT = re.compile(r"(?<![一两这那])把|将")
_ELLIPSIS = re.compile(
    r"(?:再|又|并|后|随即|随后|然后|接着|轻轻|缓缓|用力|狠狠|and |then )*(?:[把将](?:它|其))?", re.I
)
_ELEVATOR = re.compile(r"电梯|\b(?:elevator|lift)\b", re.I)
_CAST = dict[str, set[str]]


@dataclass(frozen=True, slots=True)
class _Word:
    start: int
    end: int
    kind: EventKind | Literal["actor", "prop", "anchor"]
    value: str


@dataclass(slots=True)
class _Context:
    actor: str | None
    prop: str | None = None


def _words(text: str, cast_names: _CAST) -> Iterator[_Word]:
    # Reuse the *uncapped* camera tokenizers: longest literal names, prop_mentions
    # plus 协议/文件/车票, and complete object words (手机壳 is not 手机).
    names = (_Word(a, b, "actor", text[a:b]) for a, b, _ in _actors(text, cast_names))
    props = (_Word(a, b, "prop", text[a:b]) for a, b, _ in _props(text))
    extra = (_Word(*m.span(), "prop", m[0]) for m in _EXTRA.finditer(text))
    verbs = (_Word(*m.span(), cast(EventKind, m.lastgroup), m[0]) for m in _VERB.finditer(text))
    anchors = (_Word(*m.span(), "anchor", m[0]) for m in _ANCHOR.finditer(text))
    end = 0
    for word in merge(names, props, extra, verbs, anchors, key=lambda w: w.start):
        if word.start >= end:
            yield word
            end = word.end


def _subject(text: str, left: list[_Word], lo: int, hi: int, implicit: str | None) -> str | None:
    """Targets, possessors and sources (从乙手里) are not the next subject."""
    actors = [
        w.value
        for w in left
        if w.kind == "actor"
        and not _OBJECT_MARKER.search(text[max(lo, w.start - 12) : w.start])
        and not text.startswith(("的", "手里", "手中", "那里", "身旁", "面前", "'s", "’s"), w.end)
    ]
    if actors:
        return actors[0] if len(actors) == 1 else None
    prefix = text[lo:hi].strip(_TRIM)
    return implicit if not prefix or _IMPLICIT.match(prefix) else None


def _pose(verb: str) -> str:
    value = verb.casefold()
    if "坐" in value or "座" in value or value.startswith("sit"):
        return "坐姿"
    if "跪" in value or value.startswith("kneel"):
        return "跪姿"
    if "躺" in value or value.startswith("lie"):
        return "躺姿"
    if "蹲" in value or value.startswith(("squat", "crouch")):
        return "蹲姿"
    return "站立"


def _item(text: str, words: list[_Word], lo: int, hi: int) -> str | None:
    if len(words) != 1 or _PLURAL.search(text, lo, hi):
        return None
    obj = words[0]
    if text.startswith(("旁", "上的", "里的", "的"), obj.end):
        return None
    return obj.value


# A verb is the attribution key. A longer excerpt is optional context and is
# clipped at the owning piece, never used to find the verb again by substring.
_Hit = tuple[int, int, int, EventKind, str | None, str | None, str | None]


def _clause(text: str, cast_names: _CAST, context: _Context, elevator: bool) -> Iterator[_Hit]:
    words = list(_words(text, cast_names))
    indexes = [i for i, w in enumerate(words) if w.kind not in ("actor", "prop", "anchor")]
    if not indexes:
        # Explicit position or a visible object, not an action inferred from a cast list.
        at = re.search(r"位于|在|有|是|\bis (?:at|on|in)\b", text, re.I)
        anchors = [w for w in words if w.kind == "anchor"]
        props = [w for w in words if w.kind == "prop"]
        names = [w for w in words if w.kind == "actor"]
        if at and len(anchors) == 1:
            target: str | None = anchors[0].value
            marker = min(at.start(), anchors[0].start, props[0].start if props else at.start())
            if props and not names:
                yield marker, 0, len(text), "show", None, target, _item(text, props, 0, len(text))
            elif not props and anchors[0].start >= at.end():
                actor = _subject(
                    text, [w for w in names if w.end <= at.start()], 0, at.start(), context.actor
                )
                if actor:
                    yield marker, 0, len(text), "move", actor, target, None
                    context.actor, context.prop = actor, None
                    return
        if names:
            context.actor = _subject(text, names, 0, len(text), None)
        elif not re.fullmatch(r"低头|抬头|低声|轻声|沉默|停顿|微笑|冷笑|平静|缓缓", text):
            context.actor = None
        context.prop = None
        return

    # Gaps between consecutive verbs are examined at most twice. Consume a
    # target before looking for the next subject (看向乙转身 != 乙转身).
    lo = first = 0
    indexes.append(len(words))
    for index, stop in pairwise(indexes):
        verb = words[index]
        kind = cast(EventKind, verb.kind)
        hi = words[stop].start if stop < len(words) else len(text)
        if stop < len(words) and (next_object := _NEXT_OBJECT.search(text, verb.end, hi)):
            hi = next_object.start()  # 拿起钥匙并将手机递给乙: 手机 belongs to the second verb.
        left = [w for w in words[first:index] if w.start >= lo]
        right = [w for w in words[index + 1 : stop] if w.end <= hi]
        actor = _subject(text, left, lo, verb.start, context.actor)
        target = prop = None
        key, end = verb.start, verb.end
        before, after = text[lo : verb.start], text[verb.end : hi]
        objects = [w for w in right if w.kind == "prop"]
        front = [w for w in left if w.kind == "prop"]
        people = [
            w for w in right if w.kind == "actor" and not text.startswith(("的", "'s", "’s"), w.end)
        ]
        places = [w for w in right if w.kind == "anchor"]
        if kind == "exit" and verb.value not in ("退场", "离场"):
            if elevator or _ELEVATOR.search(before) or _ELEVATOR.search(after):
                kind = "enter"
            elif after.startswith("车站") or before.endswith("车站"):
                kind = "move"
        if kind in ("move", "turn", "gaze", "enter", "exit", "pose"):
            choices = places
            if (
                people
                and kind != "pose"
                and verb.value not in ("转身", "回头", "回身", "转过身")
                and (not places or people[0].start < places[0].start)
            ):
                choices = people
            if kind == "gaze" and objects:
                target = _item(text, objects, verb.end, hi)
                end = objects[-1].end
            elif (
                kind == "gaze"
                and people
                and (len(people) > 1 or text.startswith(("、", "和", "与"), people[0].end))
            ):
                # Looking at a group does not establish one specific partner.
                end = people[-1].end
            elif choices:
                target = choices[0].value
                end = choices[0].end
            elif kind in ("move", "turn", "gaze", "pose"):
                towards = [
                    w
                    for w in left
                    if w.kind != "prop"
                    and text[max(lo, w.start - 1) : w.start] in ("向", "往", "朝", "在")
                ]
                if towards:
                    key = towards[-1].start
                    target = towards[-1].value
            if kind == "turn":
                if "背" in verb.value or verb.value.casefold() == "back to":
                    target = "背面"
                elif verb.value in ("左转", "右转"):
                    target = verb.value[0]
            if kind == "pose":
                if target and target not in ("地上", "地面"):
                    yield key, lo, end, "move", actor, target, None
                target = _pose(verb.value)
        else:
            explicit = (
                front
                if front and ("把" in before or "将" in before or "被" in before or not objects)
                else objects
            )
            if explicit:
                key = min(key, explicit[0].start)
                prop = _item(text, explicit, lo, hi)
                end = max(end, explicit[-1].end)
            elif (
                actor
                and actor == context.actor
                and kind in ("give", "place", "damage", "show")
                and _ELLIPSIS.fullmatch(before.lstrip())
            ):
                prop = context.prop
            if kind == "give" and people:
                if len(people) == 1 and not text.startswith(("、", "和", "与"), people[0].end):
                    target = people[0].value
                end = max(end, people[-1].end)
            elif kind in ("place", "show"):
                surfaces = places or [w for w in left if w.kind == "anchor"]
                if surfaces:
                    key = min(key, surfaces[-1].start)
                    target = surfaces[-1].value
                    end = max(end, surfaces[-1].end)
                elif verb.value == "推上桌":
                    target = "桌"
            if (
                not explicit
                and not prop
                and not target
                and not re.search(r"它|\bit\b", before + after, re.I)
            ):
                # A grasped wrist or an opened hand is not a tracked object.
                context.actor, context.prop = actor, None
                lo, first = end, index + 1
                continue
        context.actor, context.prop = actor, prop if kind == "take" else None
        yield key, lo, end, kind, actor, target, prop
        lo, first = end, index + 1


_Window = tuple[int, int, int, list[StageEvent]]


def _collect(
    row: SourceLine,
    field: _Field,
    clean: str,
    names: _CAST,
    windows: Iterator[_Window],
    speaker: str | None = None,
) -> None:
    raw = row.text if field == "text" else row.emotion or ""
    low, high, part, out = next(windows)
    context = _Context(speaker)
    start = 0
    elevator = False
    for stop in _CUT.finditer(clean):
        chunk = clean[start : stop.start()]
        clause = chunk.strip(_TRIM)
        base = start + len(chunk) - len(chunk.lstrip(_TRIM))
        if clause:
            for key, lo, end, kind, actor, target, prop in _clause(
                clause, names, context, elevator
            ):
                while base + key >= high:
                    low, high, part, out = next(windows)
                if base + end > high or end - key > 256:
                    # Neither fronted nor trailing objects can straddle a piece boundary.
                    context.prop = None
                    continue
                a, b = max(low, base + lo, base + end - 256), base + end
                out.append(
                    StageEvent(
                        kind=kind,
                        actor=actor,
                        target=target,
                        prop=prop,
                        field=field,
                        line_id=row.line_id,
                        source_line=row.source_line,
                        part=part,
                        span=(a, b),
                        excerpt=raw[a:b],
                    )
                )
        elevator = bool(re.search(r"电梯门.{0,4}(?:开|启)", clause))
        if stop[0] not in ("，", ","):
            context = _Context(speaker)
            elevator = False
        start = stop.end()


def scan_events(
    camera: CameraPlan, names: dict[int, tuple[str, ...]]
) -> dict[int, tuple[StageEvent, ...]]:
    """Read each source field once, including quotes that open in spoken text."""
    timing = camera.timing
    shots = timing.shots
    found: dict[int, list[StageEvent]] = {shot.shot_id: [] for shot in shots}
    slots = ((piece, found[shot.shot_id]) for shot in shots for piece in shot.pieces)
    scene = 0
    quotes: list[str] = []
    vocabulary: _CAST = {}
    for line_id, group in groupby(slots, key=lambda pair: pair[0].line_id):
        pieces = iter(group)
        first, out = next(pieces)
        unit = timing.beats.units[int(first.unit_id[1:]) - 1]
        row = unit.lines[line_id - unit.lines[0].line_id]
        if scene != unit.scene:
            scene = unit.scene
            quotes.clear()
            vocabulary = {}
            for name in names.get(scene, ()):
                if name:
                    vocabulary.setdefault(name[0], set()).add(name)
        if row.kind == "dialogue":
            if row.speaker and row.emotion and not quotes and not is_remote(row):
                visible = asserted(row.emotion, [], direction=True)
                speaker = row.speaker if row.speaker in vocabulary.get(row.speaker[0], ()) else None
                _collect(
                    row, "emotion", visible, vocabulary, iter([(0, len(visible), 1, out)]), speaker
                )
            mask_quotes(row.text, quotes)
            continue
        visible = asserted(row.text, quotes, direction=True)
        rest = ((*p.span, p.part, dest) for p, dest in pieces)
        _collect(row, "text", visible, vocabulary, chain([(*first.span, 1, out)], rest))
    return {key: tuple(events) for key, events in found.items()}
