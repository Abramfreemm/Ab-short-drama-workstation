"""Literal evidence for each 3B slot. No camera decisions or inferred cast membership."""

from __future__ import annotations

import re
from collections.abc import Iterator
from heapq import merge
from itertools import chain, groupby
from typing import Literal, Self

from pydantic import Field, model_validator

from jiang_theatre.assets import prop_mentions
from jiang_theatre.beats.contracts import Beat, SceneBoundary
from jiang_theatre.camera.visibility import asserted, complete_prop, is_remote
from jiang_theatre.models import ContractModel, SourceLine
from jiang_theatre.provenance import Positive
from jiang_theatre.timing import TimingPlan
from jiang_theatre.timing.contracts import Offset

CueKind = Literal[
    "actor",
    "prop",
    "interaction",
    "motion",
    "entry",
    "exit",
    "gaze",
    "reaction",
    "scale",
    "group",
    "conflict",
    "reveal",
    "tender",
    "breakdown",
    "decision",
    "discovery",
    "closure",
    "secret",
    "silence",
    "detail",
]
CueField = Literal["text", "emotion", "header"]


class VisualCue(ContractModel):
    kind: CueKind
    field: CueField
    source_line: Positive
    line_id: Positive | None = None
    span: tuple[Offset, Positive]
    excerpt: str = Field(min_length=1, max_length=240, strict=True)

    @model_validator(mode="after")
    def check_span(self) -> Self:
        if (self.field == "header") != (self.line_id is None):
            raise ValueError("仅场头证据不关联正文 ID")
        if self.span[1] - self.span[0] != len(self.excerpt):
            raise ValueError("线索原词长度与字符范围不符")
        return self


# A scene heading establishes space, not a particular person, object or action.
_SPACE: tuple[tuple[CueKind, str], ...] = (
    (
        "scale",
        r"空旷|开阔|辽阔|广阔|广袤|浩瀚|一望无际|天际线|城市全景|群山|旷野|草原|荒原|沙漠|大海|海面|海岸|广场|体育场|站台|机场|码头|大会堂|大厅|大会议室|\b(?:panorama|vast|skyline|plaza|stadium|platform)\b",
    ),
    (
        "group",
        r"人群|人潮|人山人海|众人|众多|一群|一众|围满|挤满|坐满|两人|二人|三人|多人|几人|大伙|\b(?:crowds?|group|both|two people)\b",
    ),
)
_ENTRY = r"推门而入|破门而入|夺门而入|走进|走入|冲进|冲入|跑进|跑入|迈进|踏入|闯入|闯进|入场|进场|进门|进屋|进入|\b(?:enters?|walks? in|rushes? in)\b"
_EXIT = r"夺门而出|推门而出|走出|跑出|冲出|退出|退场|离场|离开|离去|出门|走远|走开|\b(?:exits?|leaves?|walks? out|rushes? out)\b"
_VISUAL: tuple[tuple[CueKind, str], ...] = (
    ("entry", _ENTRY),
    ("exit", _EXIT),
    (
        "motion",
        _ENTRY
        + "|"
        + _EXIT
        + r"|奔跑|奔向|飞奔|跑向|跑来|跑去|冲向|快步走|走向|走来|走去|走过|穿过|穿行|追上|追赶|追逐|后退|退后|逼近|靠近|逃跑|逃离|疾驰|\b(?:walks?|runs?|chases?|sprints?|rushes?|approaches?)\b",
    ),
    (
        "gaze",
        r"看向|看见|望向|望着|凝望|注视|凝视|盯着|盯住|看着|直视|目光落在|视线落在|仰望|俯视|\b(?:looks? (?:at|toward|towards)|gazes? at|stares? at|sees?)\b",
    ),
    (
        "silence",
        r"沉默|静默|停顿|顿了顿|停了停|良久|无言|一言不发|鸦雀无声|寂静|\b(?:silence|silent|pauses?|beat)\b",
    ),
    (
        "detail",
        r"指尖|手指|指节|指腹|掌心|双手|左手|右手|手掌|手背|手腕|拳头|泪水|眼泪|握紧|攥紧|握住|攥住|撕碎|撕毁|拍桌|捶桌|按下|居高临下|抬头|低头|背对着?(?:镜头|摄影机)|背向镜头|\b(?:fingertips?|fingers?|hands?|tears|back to (?:the )?camera)\b",
    ),
)
_WORDS = tuple((kind, re.compile(pattern, re.I)) for kind, pattern in _SPACE + _VISUAL)


_Hit = tuple[int, int, CueKind]
_Names = dict[str, set[str]]
_Window = tuple[int, int, list[VisualCue]]


def _actors(text: str, names: _Names) -> Iterator[_Hit]:
    # Literal, longest first. SourceLine caps a speaker at 40 code points, so this
    # lookup costs at most 40 probes per position regardless of the cast size.
    i = 0
    while i < len(text):
        if choices := names.get(text[i]):
            for end in range(min(len(text), i + 40), i, -1):
                if text[i:end] in choices:
                    if not (
                        (i and text[i - 1].isascii() and text[i - 1].isalnum())
                        or (end < len(text) and text[end].isascii() and text[end].isalnum())
                    ):
                        yield i, end, "actor"
                    i = end - 1
                    break
        i += 1


_EXTRA = re.compile(
    r"协议书?|转账截图|截图|报告原件|车票|机票|票据|票根|文件袋|文件夹|文件|(?<=的)票(?=[。；，）)]|$)|\b(?:ticket|receipt|agreement)\b",
    re.I,
)


def _props(text: str) -> Iterator[_Hit]:
    assets = ((a, -b) for _, a, b in prop_mentions(text))
    extra = ((m.start(), -m.end()) for m in _EXTRA.finditer(text))
    covered = 0
    for start, negative_end in merge(assets, extra):
        if start >= covered:
            covered = -negative_end  # e.g. 离婚协议书, not also 协议书
            if complete_prop(text, covered):
                yield start, covered, "prop"


_VERB = r"拿起|拿着|拿走|拿过|接过|接住|取出|取下|取回|掏出|放下|放回|捡起|举起|抓住|握住|握紧|攥紧|攥着|手持|递出|递上|扔下|丢下|戴上|摘下|撕碎|撕毁|撕破|摔碎|摔坏|砸碎|砸坏|打碎|损坏|折断|烧毁|修好"
_MODIFIER = r"(?:桌上|手中|手里|包里|地上)?的?(?:这|那|另)?[一二三两]?[部份台只个瓶杯枚张把支封叠]?(?:泛黄的|破旧的|被踩皱的|[新旧]|[黑白红蓝金银灰]色?的?)?"
_BEFORE = re.compile(
    rf"(?:(?:{_VERB})了?{_MODIFIER}|\b(?:picks? up|puts? down|grabs?|places?|drops?|holds?|takes?|smashes|breaks?) (?:the |an? |his |her )?)\Z",
    re.I,
)
_FRONT = re.compile(rf"(?:把|将){_MODIFIER}\Z")
_AFTER = re.compile(
    rf"(?:重新|一页页|一张张|狠狠|用力|猛地|轻轻|缓缓)?(?:{_VERB}|戴好|递给|交给|还给|塞给|推上桌|放在|放到|扔在|扔进|放进)"
)


def _operated(text: str, start: int, end: int, lo: int, hi: int) -> bool:
    # No free-form gap between the verb and its object. Neither the verb nor a
    # fronting marker may be supplied by an adjacent piece, even in the same slot.
    before = text[max(lo, start - 32) : start]
    after = text[end : min(hi, end + 32)]
    if _BEFORE.search(before) and not after.startswith(("旁", "里的", "上的", "的")):
        return True
    if after.startswith("被"):
        return bool(_AFTER.match(after, 1))
    return bool(_FRONT.search(before) and _AFTER.match(after))


def _words(text: str, kind: CueKind, pattern: re.Pattern[str]) -> Iterator[_Hit]:
    for match in pattern.finditer(text):
        yield *match.span(), kind


def _collect(
    source: SceneBoundary | SourceLine,
    field: CueField,
    text: str,
    windows: Iterator[_Window],
    *,
    names: _Names | None = None,
    beats: tuple[Beat, ...] = (),
    quotes: list[str] | None = None,
) -> None:
    line_id = source.line_id if isinstance(source, SourceLine) else None
    clean = asserted(text, quotes if quotes is not None else [], direction=names is not None)
    story: list[_Hit] = []
    for beat in beats:
        if (
            beat.line_id == line_id
            and beat.field == field
            and beat.kind != "action"
            and (beat.kind != "reaction" or names is not None)
            and clean[slice(*beat.span)] == beat.excerpt
        ):
            story.append((*beat.span, beat.kind))
    # 3A gives one exact position per tag/field. Its count supplies no further positions.
    streams: list[Iterator[_Hit]] = [iter(sorted(story))]
    if names is not None:
        streams.extend((_actors(clean, names), _props(clean)))
    if names is not None or field == "header":
        patterns = _WORDS if names is not None else _WORDS[: len(_SPACE)]
        streams.extend(_words(clean, kind, pattern) for kind, pattern in patterns)

    lo, hi, out = next(windows)
    for start, end, kind in merge(*streams):
        while start >= hi:
            lo, hi, out = next(windows)
        if end > hi:
            continue
        kinds = [kind]
        if kind == "prop" and _operated(clean, start, end, lo, hi):
            kinds.append("interaction")
        for tag in kinds:
            if sum(cue.kind == tag for cue in out) < 3:
                out.append(
                    VisualCue(
                        kind=tag,
                        field=field,
                        source_line=source.source_line,
                        line_id=line_id,
                        span=(start, end),
                        excerpt=text[start:end],
                    )
                )


def scan_cues(timing: TimingPlan) -> dict[int, tuple[VisualCue, ...]]:
    """Return bounded, source-ordered evidence for every timed shot, including empty ones."""
    cast: dict[int, _Names] = {}
    for unit in timing.beats.units:
        names = cast.setdefault(unit.scene, {})
        for row in unit.lines:
            if row.kind == "dialogue" and row.speaker and not is_remote(row):
                names.setdefault(row.speaker[0], set()).add(row.speaker)

    shots = timing.shots
    found: dict[int, list[VisualCue]] = {shot.shot_id: [] for shot in shots}
    slots = ((piece, found[shot.shot_id]) for shot in shots for piece in shot.pieces)
    scene = 0
    quotes: list[str] = []
    # Validated 3B lines are contiguous in playback order, including across segments.
    for line_id, group in groupby(slots, key=lambda pair: pair[0].line_id):
        pieces = iter(group)
        first, out = next(pieces)
        unit = timing.beats.units[int(first.unit_id[1:]) - 1]
        row = unit.lines[line_id - unit.lines[0].line_id]
        if scene != unit.scene:
            scene = unit.scene
            quotes.clear()
            heading = timing.beats.scenes[scene - 1]
            _collect(heading, "header", heading.header, iter([(0, len(heading.header), out)]))
        names = cast[scene]
        onsite = row.kind == "action" or bool(row.speaker and not is_remote(row))
        if row.emotion and not quotes:
            _collect(
                row,
                "emotion",
                row.emotion,
                iter([(0, len(row.emotion), out)]),
                names=names if onsite else None,
                beats=unit.beats,
            )
        rest = ((p.span[0], p.span[1], target) for p, target in pieces)
        windows = chain([(first.span[0], first.span[1], out)], rest)
        _collect(
            row,
            "text",
            row.text,
            windows,
            quotes=quotes,
            beats=unit.beats,
            names=names if row.kind == "action" else None,
        )
    return {shot_id: tuple(cues) for shot_id, cues in found.items()}
