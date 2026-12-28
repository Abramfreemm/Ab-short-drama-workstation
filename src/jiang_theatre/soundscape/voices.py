"""Resolve a voice from the dialogue row, not from the camera's visible subject."""

from __future__ import annotations

import re

from jiang_theatre.acting.contracts import ActingFrame
from jiang_theatre.acting.plan import ActingPlan
from jiang_theatre.camera.visibility import asserted
from jiang_theatre.models import SourceLine
from jiang_theatre.parser import _VO_RE
from jiang_theatre.soundscape.contracts import Basis, Route, Tone, VoiceMark
from jiang_theatre.text import validate_script_text
from jiang_theatre.timing.meter import _STYLES

_OS = re.compile(r"内心|心声|(?<![a-z])o\.?s\.?(?![a-z])", re.I)
_VO = re.compile(r"旁白|(?<![a-z])(?:v\.?o\.?|voice[- ]?over|narrator)(?![a-z])", re.I)
_SUFFIX = re.compile(r"内心OS|内心独白|心声|旁白|画外音|O\.?S\.?|V\.?O\.?", re.I)


def voice_marks(acting: ActingPlan, source: str) -> tuple[VoiceMark, ...]:
    """Capture only the old parser's collapsed voice suffix after checking the source."""
    base = acting.grade.lighting.book.base
    beats = base.blocking.camera.timing.beats
    source = validate_script_text(source)
    base.verify_source(source, source_map=beats.source_map)
    raw = source.split("\n")
    marks = []
    for unit in beats.units:
        for row in unit.lines:
            if row.voice != "vo" or row.emotion != "画外音":
                continue
            line = raw[row.source_line - 1].strip()
            m = _VO_RE.match(line)
            token = _SUFFIX.search(line, m.end(1), m.start(2)) if m else None
            marks.append(
                VoiceMark(source_line=row.source_line, marker=token[0] if token else "画外音")
            )
    return tuple(marks)


def route(row: SourceLine, marker: str | None, channel: str) -> Route:
    if row.kind == "action":
        return "none"
    if not row.speaker:
        return "anonymous"
    if channel == "画外音":
        label = marker or row.emotion or ""
        if _OS.search(label):
            return "os"
        if _VO.search(label):
            return "vo"
        return "offscreen"
    if channel != "远端":
        return "onsite"
    source = f"{row.speaker} {row.emotion or ''}"
    if _VO.search(source):
        return "vo"
    if _OS.search(source):
        return "os"
    if re.search(r"电话|听筒|\b(?:speaker)?phone\b", source, re.I):
        return "phone"
    if re.search(r"对讲机|\bradio\b", source, re.I):
        return "radio"
    if re.search(r"广播|扬声器|\bbroadcast\b", source, re.I):
        return "broadcast"
    return "remote"


_TONES: dict[str, Tone] = {
    "anger": "angry",
    "sorrow": "restrained",
    "restraint": "restrained",
    "shock": "tense",
    "fear": "tense",
    "warmth": "warm",
}
_STYLE: dict[str, Tone] = {"angry": "angry", "choked": "choked", "tense": "tense", "quiet": "quiet"}
_ADVICE: dict[Tone, str] = {
    "neutral": "按原句意自然说完",
    "angry": "咬字清楚，力度落在实词上",
    "tense": "字头紧，别吞掉句尾",
    "choked": "声线略滞，保持字音可辨",
    "quiet": "降低音量，保留清晰的字尾",
    "warm": "起声放轻，尾音柔和",
    "restrained": "收住音量，句尾不拖长",
    "question": "带着疑问说，问意落在句末",
    "firm": "重心靠前，句尾收住",
}


def tone_for(
    row: SourceLine, first: ActingFrame, owner: str | None, *, quoted: bool = False
) -> tuple[Tone, Basis]:
    if quoted:
        return "neutral", "plain"
    note = asserted(row.emotion or "", [], direction=True)
    # Timing can reserve time for any explicit stage note. A different person's
    # voice in that note must never become the delivery of this line.
    for c in first.cues:
        if c.kind == "voice" and c.field == "emotion" and c.actor != owner:
            lo, hi = c.span
            # A timing preface such as “停顿，轻声” is not a change of subject.
            if c.actor is None and re.fullmatch(
                r"\s*(?:停顿|停了停|顿了顿|停一拍|pauses?|beat)\s*[,，]\s*", note[:lo], re.I
            ):
                continue
            note = note[:lo] + " " * (hi - lo) + note[hi:]
    for pattern, style, _, _ in _STYLES:
        if pattern.search(note):
            return _STYLE[style], "explicit"
    if re.search(r"平静|克制|冷冷|冷静|\bcalmly\b", note, re.I):
        return "restrained", "explicit"
    if re.search(r"温柔|柔声|\bgently\b", note, re.I):
        return "warm", "explicit"
    if re.search(r"坚定|果断|\bfirmly\b", note, re.I):
        return "firm", "explicit"
    if re.search(r"反问|质问", note):
        return "question", "explicit"
    for a in first.actors:
        if (
            a.role == "speaker"
            and a.character_id == first.speaker_id
            and "disabled" not in a.guards
            and a.tone in _TONES
        ):
            return _TONES[a.tone], "acting"
    if row.text.rstrip(' ”’"」』').endswith(("?", "？")):
        return "question", "dialogue"
    return "neutral", "plain"


def advice(tone: Tone, part: int, final: bool) -> str:
    if part > 1:
        return "接前片声线，按句意收尾" if final else "接前片声线，不因切镜重新起声"
    if final:
        return _ADVICE[tone]
    start = "按原句意自然起声" if tone == "neutral" else _ADVICE[tone]
    return start + "，按标点停连，不因切镜重读"
