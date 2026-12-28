"""Literal performance directions on the effective cut, independent of visibility and grading."""

from __future__ import annotations

import re
from collections.abc import Iterator
from itertools import groupby
from typing import Literal, Self

from pydantic import Field, model_validator

from jiang_theatre.acting.directions import Tone as Tone
from jiang_theatre.beats.signals import _END, mask_quotes
from jiang_theatre.blocking.events import StageEvent
from jiang_theatre.blocking.inputs import Roster, roster
from jiang_theatre.camera.cues import _actors
from jiang_theatre.camera.visibility import _REMOTE, asserted, is_remote
from jiang_theatre.grading.plan import GradePlan
from jiang_theatre.models import ContractModel
from jiang_theatre.provenance import Positive
from jiang_theatre.timing.contracts import Offset

Kind = Literal["expression", "eyes", "breath", "body", "voice"]
_Hit = tuple[int, int, str | None, Kind, Tone]


class ActingCue(ContractModel):
    frame_id: Positive
    line_id: Positive
    source_line: Positive
    field: Literal["text", "emotion"]
    span: tuple[Offset, Positive]
    excerpt: str = Field(strict=True, min_length=1, pattern=r"\S")
    actor: str | None = Field(default=None, strict=True, min_length=1, pattern=r"\S")
    kind: Kind
    tone: Tone

    @model_validator(mode="after")
    def check_span(self) -> Self:
        if self.span[1] - self.span[0] != len(self.excerpt):
            raise ValueError("表演摘录与原文区间长度不符")
        return self


# One match per phrase; these are literal descriptions, not inferred emotions.
_RULES: tuple[tuple[Kind, Tone, str], ...] = (
    ("expression", "shock", r"愣住|愣在原地|怔住|一怔|脸色骤变|\b(?:freezes?|stunned)\b"),
    (
        "expression",
        "restraint",
        r"皱(?:了皱)?眉|蹙眉|眉头(?:紧皱|微蹙)|抿(?:紧|了抿)?嘴唇?|抿唇|冷笑|\bfrowns?\b",
    ),
    ("expression", "anger", r"咬紧牙关|咬牙切齿|青筋暴起"),
    ("expression", "warmth", r"微笑|嘴角(?:微微)?上扬|露出(?:一点|一丝)?笑意|\bsmil(?:es?|ing)\b"),
    ("expression", "sorrow", r"苦笑|嘴唇(?:微颤|颤抖)|泪流满面"),
    ("eyes", "shock", r"瞪大(?:双眼|眼睛)|瞳孔(?:骤缩|一缩)"),
    ("eyes", "sorrow", r"眼眶(?:泛红|发红|一红|湿润)|眼含泪光|泪水滑落"),
    ("eyes", "restraint", r"(?:眼神|目光)冰冷|(?:移开|避开|收回)(?:目光|视线)|垂眸|垂下眼帘"),
    ("eyes", "fear", r"(?:眼神|目光)闪躲|眼神惊恐"),
    (
        "eyes",
        "neutral",
        r"看向|望向|看着|望着|凝视|注视|盯着|直视|闭(?:上)?(?:双眼|眼睛?)|睁(?:开)?眼睛?|眨眼|抬眼|\b(?:looks? at|blinks?)\b",
    ),
    (
        "breath",
        "restraint",
        r"屏住呼吸|屏息|深吸(?:了)?一口气|深呼吸|\bholds? (?:her|his|their) breath\b",
    ),
    ("breath", "shock", r"倒吸(?:了)?一口(?:凉|冷)?气|呼吸一滞|\bgasps?\b"),
    ("breath", "fear", r"呼吸急促|喘着粗气"),
    ("breath", "neutral", r"叹(?:了)?(?:一口)?气|松了口气|\bsighs?\b"),
    (
        "body",
        "neutral",
        r"低头|抬头|点(?:了点)?头|摇(?:了摇)?头|\b(?:nods?|shakes? (?:her|his|their) head)\b",
    ),
    ("body", "fear", r"(?:双手|手指|指尖|肩膀|身体|浑身)(?:微颤|发抖|颤抖)|瑟瑟发抖|\btrembles?\b"),
    ("body", "anger", r"[握攥]紧(?:双拳|拳头)|拍桌"),
    ("body", "restraint", r"揉(?:了揉)?眉心|指节发白|肩背绷紧"),
    ("voice", "anger", r"怒吼|怒斥|怒喝|咆哮|\b(?:shouts?|shouting|yells?)\b"),
    ("voice", "fear", r"声音发[颤抖]|颤声"),
    ("voice", "sorrow", r"哽咽|抽泣|泣不成声|\b(?:sobs?|sobbing)\b"),
    ("voice", "warmth", r"柔声|轻声|\bsoftly\b"),
    ("voice", "restraint", r"低声|压低声音|喃喃|\b(?:whispers?|whispering|quietly)\b"),
)
_WORD = re.compile("|".join(f"({pattern})" for _, _, pattern in _RULES), re.I)
_DELIVERY = re.compile(r"平静|冷冷|\bcalmly\b", re.I)
_REPORT = re.compile(
    r"若|或许|即将|将要|将会|昨天|当年|曾经|记得|闪回|传闻|传言|据称|听闻|说|讲述|告诉|声称|表示|描述|复述|写着|念道|台词|"
    r"(?:照片|屏幕|视频|电视|录音|录像|手机)[里中上]|电话那边|传来|"
    r"\b(?:says?|said|tells?|told|recalls?|reports?|would|may|could|perhaps|will|yesterday)\b",
    re.I,
)
_COMMA = re.compile(r"[，,]+|\Z")
_LEAD = re.compile(
    r"(?:只见|此时|这时|忽然|突然|随后|接着|而|但|可|却|再|又|并|随即|然后|猛地|缓缓|轻轻|微微|慢慢|终于|第一次|居高临下|正|仍|and|then|slowly|\s)*",
    re.I,
)


def _subject(
    clause: str, names: dict[str, set[str]], event: StageEvent | None, prior: str | None
) -> tuple[str | None, int]:
    """Return the subject and how far into the clause that reading is safe."""
    mentions = _actors(clause, names)
    head = next(mentions, None)
    limit = len(clause)
    if head:
        a, b, _ = head
        if _LEAD.fullmatch(clause, 0, a):
            tail = clause[b:].lstrip()
            if tail.startswith(("和", "与", "、", "跟", "们", "'s", "’s")):
                return None, limit
            if tail.startswith("的") and not _WORD.match(tail, 1):
                return None, limit
            # A second name without a clause break may introduce a new subject.
            # Keep the first verb (看向乙), never promote 乙 to performer.
            other = next(mentions, None)
            if other and not clause[b : other[0]].strip().endswith(("对", "向着", "朝")):
                limit = other[0]
            return clause[a:b], limit
        if clause[:a].strip() in ("对", "向", "朝", "对着", "朝着"):
            return prior, limit
    if event and (not head or event.actor == prior):
        return event.actor, limit
    lead = _LEAD.match(clause)
    if lead and (lead.end() == limit or _WORD.match(clause, lead.end())):
        return prior, limit
    return None, limit


def _matches(
    text: str, names: dict[str, set[str]], events: Iterator[StageEvent], speaker: str | None
) -> Iterator[_Hit]:
    event = next(events, None)
    start = 0
    for stop in _END.finditer(text):
        sentence = text[start : stop.start()]
        base = start
        start = stop.end()
        if _REMOTE.search(sentence) or _REPORT.search(sentence):
            continue
        actor = speaker
        lo = 0
        for cut in _COMMA.finditer(sentence):
            chunk = sentence[lo : cut.start()]
            offset = base + lo
            lo = cut.end()
            while event and event.span[0] < offset:
                event = next(events, None)
            local = event if event and event.span[0] < base + cut.start() else None
            clause = chunk.strip(" \t　（(【[）)】]")
            if not clause:
                continue
            offset += chunk.index(clause)
            if speaker and _DELIVERY.fullmatch(clause):
                yield offset, offset + len(clause), speaker, "voice", "restraint"
                continue
            actor, limit = _subject(clause, names, local, actor)
            for word in _WORD.finditer(clause):
                if word.lastindex is None:
                    raise ValueError("缺少表演词分类")
                if word.start() >= limit:
                    actor = None
                kind, tone, _ = _RULES[word.lastindex - 1]
                yield offset + word.start(), offset + word.end(), actor, kind, tone


def extract_acting_cues(
    grade: GradePlan, *, registry: Roster | None = None
) -> tuple[ActingCue, ...]:
    """Read each source field once; a split word belongs only to its final fragment."""
    book = grade.lighting.book
    blocking = book.base.blocking
    if registry is None:
        registry = roster(blocking.camera, blocking.cast, blocking.pack)
    rows = {r.line_id: r for unit in blocking.camera.timing.beats.units for r in unit.lines}
    result: list[ActingCue] = []
    scene = 0
    quotes: list[str] = []
    names: dict[str, set[str]] = {}
    for line_id, group in groupby(enumerate(book.current.frames, 1), lambda pair: pair[1].line_id):
        parts = list(group)
        fid, stage = parts[0]
        if stage.scene != scene:
            scene = stage.scene
            quotes.clear()
            names.clear()
            for name in registry.names[scene]:
                names.setdefault(name[0], set()).add(name)
        row = rows[line_id]
        field: Literal["text", "emotion"]
        if row.kind == "dialogue":
            onsite = not quotes and not is_remote(row)
            mask_quotes(row.text, quotes)
            if not onsite or not row.emotion:
                continue
            field, raw = "emotion", row.emotion
            clean = asserted(raw, [], direction=True)
        else:
            field, raw = "text", row.text
            clean = asserted(raw, quotes, direction=True)
        events = (e for _, part in parts for e in part.events if e.field == field)
        index = 0
        for a, b, actor, kind, tone in _matches(clean, names, events, row.speaker):
            if len(result) >= 20_000:
                raise ValueError("表演原词超过 20000 项，请按集处理")
            while field == "text" and b > stage.span[1]:
                index += 1
                fid, stage = parts[index]
            result.append(
                ActingCue(
                    frame_id=fid,
                    line_id=line_id,
                    source_line=row.source_line,
                    field=field,
                    span=(a, b),
                    excerpt=raw[a:b],
                    actor=registry.resolve(scene, actor) if actor else None,
                    kind=kind,
                    tone=tone,
                )
            )
    return tuple(result)
