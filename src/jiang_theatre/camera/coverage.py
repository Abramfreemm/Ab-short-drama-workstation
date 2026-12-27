"""Group whole 3B slots, and ground every visible subject in a local source or dialogue turn."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from jiang_theatre.camera.contracts import Audio, CameraOptions, Focus, Purpose
from jiang_theatre.camera.cues import VisualCue
from jiang_theatre.camera.visibility import is_remote
from jiang_theatre.models import SourceLine
from jiang_theatre.pacing import PRESETS
from jiang_theatre.timing import TimedShot, TimingPlan

_BACK = re.compile(
    r"背对(?:着)?(?:镜头|摄影机)|背影|背面|背向镜头|\bback to (?:the )?camera\b", re.I
)
_SOLO = re.compile(
    r"自言自语|独白|自语|独自|独处|\b(?:to (?:myself|herself|himself|themselves)|soliloquy|alone)\b",
    re.I,
)
_PUNCT = re.compile(r"[，,。；;、！？!?\n]|\.(?=\s|$)")
_EVENTS = {
    "prop",
    "interaction",
    "motion",
    "entry",
    "exit",
    "gaze",
    "reaction",
    "conflict",
    "reveal",
    "breakdown",
    "decision",
    "discovery",
    "closure",
    "secret",
    "silence",
    "detail",
    "group",
    "tender",
}


@dataclass(frozen=True, slots=True)
class Take:
    episode: int
    scene: int
    segment: int
    slots: tuple[TimedShot, ...]
    rows: tuple[SourceLine, ...]
    cues: tuple[VisualCue, ...]
    opening: bool
    last: bool
    remote: bool
    back: bool

    @property
    def first(self) -> int:
        return self.slots[0].shot_id

    @property
    def duration(self) -> int:
        return self.slots[-1].end_ms - self.slots[0].start_ms

    @property
    def speaker(self) -> str | None:
        return self.rows[0].speaker

    @property
    def onsite(self) -> bool:
        return (
            self.rows[0].kind == "dialogue"
            and self.rows[0].voice == "say"
            and bool(self.speaker)
            and not self.remote
        )

    def cue(self, *kinds: str) -> VisualCue | None:
        return next((c for c in self.cues if c.kind in kinds), None)

    @property
    def solo(self) -> bool:
        return any(_SOLO.search(r.emotion or "") for r in self.rows)

    @property
    def gaze_partner(self) -> str | None:
        if (
            not self.onsite
            or self.back
            or self.solo
            or self.cue("entry", "exit", "group", "motion")
        ):
            return None
        targets = {
            c.excerpt
            for c in self.cues
            if c.field == "emotion"
            and c.kind == "actor"
            and c.excerpt != self.speaker
            and (gaze := self.related(c, "gaze"))
            and self._direct_target(gaze, c)
        }
        return next(iter(targets)) if len(targets) == 1 else None

    def _direct_target(self, gaze: VisualCue, actor: VisualCue) -> bool:
        # Looking toward someone's empty seat is not proof the person is present.
        row = next(r for r in self.rows if r.line_id == actor.line_id)
        note = row.emotion or ""
        between = note[gaze.span[1] : actor.span[0]].strip()
        following = note[actor.span[1] :].lstrip()
        return not between and (not following or following[0] in "，。；！,;.!")

    def related(self, target: VisualCue, kind: str) -> VisualCue | None:
        """Same-clause, earlier cue only; do not borrow an unrelated character's gaze."""
        row = next(r for r in self.rows if r.line_id == target.line_id)
        field = row.text if target.field == "text" else row.emotion or ""
        return max(
            (
                c
                for c in self.cues
                if c.kind == kind
                and c.line_id == target.line_id
                and c.field == target.field
                and c.span[1] <= target.span[0]
                and target.span[0] - c.span[1] <= 32
                and not _PUNCT.search(field[c.span[1] : target.span[0]])
            ),
            key=lambda c: c.span[0],
            default=None,
        )


@dataclass(frozen=True, slots=True)
class Choice:
    purpose: Purpose
    focus: Focus
    audio: Audio
    why: str


@dataclass(frozen=True, slots=True)
class Partner:
    name: str
    timing_id: int
    end_ms: int


class Conversation:
    """At most two recent on-site turns. A break invalidates the proposed pairing."""

    def __init__(self) -> None:
        self.turns: list[Partner] = []

    def update(self, take: Take) -> tuple[Partner | None, bool]:
        if take.opening:
            self.turns.clear()
        if (
            not take.onsite
            or take.speaker is None
            or take.cue("entry", "exit", "group")
            or take.solo
            or take.back
        ):
            self.turns.clear()
            return None, False
        name = take.speaker
        previous = self.turns[-1] if self.turns else None
        continuing = previous is not None and previous.name == name
        ambiguous = len(self.turns) == 2 and all(t.name != name for t in self.turns)
        if ambiguous:
            self.turns.clear()
        self.turns = [
            t for t in self.turns if t.name != name and take.slots[0].start_ms - t.end_ms <= 6000
        ]
        other = self.turns[-1] if self.turns else None
        self.turns.append(Partner(name, take.slots[-1].shot_id, take.slots[-1].end_ms))
        return other, continuing


def _can_hold(
    slots: list[TimedShot],
    nxt: TimedShot,
    by_id: dict[int, tuple[VisualCue, ...]],
    rows: dict[int, SourceLine],
    options: CameraOptions,
    desired: int,
) -> bool:
    if options.density == "dense" or nxt.pieces[0].unit_id != slots[0].pieces[0].unit_id:
        return False
    prior = slots[-1].pieces[-1]
    first = nxt.pieces[0]
    if first.part == 1 and rows[first.line_id].emotion:
        return False
    if rows[first.line_id].emotion != rows[prior.line_id].emotion:
        return False
    if any(
        is_remote(rows[p.line_id]) != is_remote(rows[prior.line_id])
        for slot in (slots[-1], nxt)
        for p in slot.pieces
    ):
        return False
    if any(c.kind in _EVENTS for c in (*by_id[nxt.shot_id], *by_id[slots[-1].shot_id])):
        return False
    if rows[first.line_id].kind == "action":
        before = tuple(c.excerpt for c in by_id[slots[-1].shot_id] if c.kind == "actor")
        after = tuple(c.excerpt for c in by_id[nxt.shot_id] if c.kind == "actor")
        if before != after:
            return False
    duration = nxt.end_ms - slots[0].start_ms
    if options.density == "sparse":
        return duration <= min(12000, desired * 4)
    # In auto mode keep very short tails or an unpunctuated continuation in one shot.
    return duration <= 2 * desired and (
        prior.cut in ("word", "forced", "space")
        or min(nxt.duration_ms, slots[-1].duration_ms) < 1100
    )


def takes(
    timing: TimingPlan, options: CameraOptions, by_id: dict[int, tuple[VisualCue, ...]]
) -> Iterator[Take]:
    rows = {r.line_id: r for u in timing.beats.units for r in u.lines}
    desired = round(PRESETS[timing.options.pace_mode].shot_seconds * 1000)
    previous_scene = 0
    for episode in timing.episodes:
        for i, segment in enumerate(episode.segments):
            groups: list[list[TimedShot]] = []
            for slot in segment.shots:
                if groups and _can_hold(groups[-1], slot, by_id, rows, options, desired):
                    groups[-1].append(slot)
                else:
                    groups.append([slot])
            final_segment = (
                i + 1 == len(episode.segments) or episode.segments[i + 1].scene != segment.scene
            )
            for index, group in enumerate(groups):
                body = tuple(
                    rows[key] for key in dict.fromkeys(p.line_id for t in group for p in t.pieces)
                )
                cues = tuple(c for t in group for c in by_id[t.shot_id])
                remote = any(is_remote(row) for row in body)
                back = any(_BACK.search(row.emotion or "") for row in body)
                yield Take(
                    episode.episode,
                    segment.scene,
                    segment.segment_id,
                    tuple(group),
                    body,
                    cues,
                    previous_scene != segment.scene,
                    final_segment and index == len(groups) - 1,
                    remote,
                    back,
                )
                previous_scene = segment.scene


def _space(take: Take) -> Focus:
    return Focus(role="environment", label=f"场 {take.scene} 环境")


def choose_subject(take: Take, other: Partner | None, continuing: bool, exchange: int) -> Choice:
    """Decide whom to frame separately from who owns the unchanged voice track."""
    row = take.rows[0]
    dialogue = row.kind == "dialogue"
    person = take.speaker
    if dialogue and row.voice == "vo":
        return Choice(
            "画外音",
            _space(take),
            "画外音",
            "保留原画外音，在环境上承接，不为声音补口型或到场人物。",
        )
    if dialogue and take.remote and not all(is_remote(r) for r in take.rows):
        return Choice(
            "声源切换",
            _space(take),
            "混合声源",
            "本排时镜兼有远端与现场标记，保留各片原声并以环境过渡，暂不指定口型。",
        )
    if dialogue and take.remote:
        return Choice(
            "远端对白",
            _space(take),
            "远端",
            "说话人标记或括注提示远端声音，留在本场，不推断对方在镜内。",
        )
    if dialogue and person is None:
        return Choice(
            "未署名",
            Focus(role="anonymous", label="未署名对白环境"),
            "未署名",
            "没有可靠的说话人，保留原声，不指定人物正脸。",
        )
    audio: Audio = "同期" if dialogue else "无对白"
    off: Audio = "画外续声" if dialogue else "无对白"
    actor = take.cue("actor")
    # A one-slot scene has no later opportunity for an insert or reaction. Let
    # its main event establish the scene rather than replacing it with a wide.
    single_event = take.last and take.cue("interaction", "reaction", "silence")
    if take.opening and not single_event:
        if dialogue and person:
            return Choice(
                "建立",
                Focus(role="speaker", label=person),
                audio,
                "新场从发言人和周围空间开始，台词按原时码进入，不增设空镜。",
            )
        return Choice(
            "建立",
            _space(take),
            audio,
            "新场先交代空间，当前动作在同一时段内发生，不提前展示后文。",
        )
    reaction = take.cue("reaction")
    interaction = take.cue("interaction")
    prop = interaction or take.cue("prop")
    # A strong reaction explicitly belongs to the named speaker. An action line
    # can contain two different people; do not assign the second person's prop to the first.
    if reaction and not take.back and (not interaction or dialogue):
        if dialogue and person and reaction.field == "emotion":
            return Choice(
                "反应",
                Focus(role="speaker", label=person),
                audio,
                "发言括注明确写出反应，先看表情变化，声音仍属于本人。",
            )
        if not dialogue and (reactor := take.related(reaction, "actor")):
            return Choice(
                "反应",
                Focus(role="actor", label=reactor.excerpt),
                audio,
                "动作中人物与反应同句出现，保留表情变化。",
            )
        if not dialogue:
            return Choice(
                "反应",
                Focus(role="action", label="原文反应动作"),
                audio,
                "动作有反应依据，但没有足以指认的姓名，不代入发言人。",
            )
    if prop and (interaction or not dialogue or prop.field == "emotion"):
        return Choice(
            "道具",
            Focus(role="prop", label=prop.excerpt),
            off,
            "动作或括注中有明确的实物操作，取物件及接触动作，不推定归属。"
            if interaction
            else "当前可见描述中有物件原词，保留画面细节，不把台词提及当作出镜。",
        )
    if (
        (detail := take.cue("detail"))
        and not take.back
        and detail.excerpt
        in ("指尖", "手指", "拍桌", "撕碎", "握紧", "攥紧", "握住", "泪水", "眼泪", "双手", "手腕")
    ):
        return Choice(
            "细节",
            Focus(role="detail", label=detail.excerpt),
            off,
            "用原文写明的局部动作承接情绪，不补造新的道具。",
        )
    if dialogue and person:
        if target := take.gaze_partner:
            return Choice(
                "双人关系",
                Focus(role="pair", label=person, partner=target),
                audio,
                "括注直接写明视线对象，优先交代这两人的关系，不沿用先前说话人。",
            )
        if (
            other
            and continuing
            and not take.cue("conflict", "reveal", "decision", "breakdown", "motion", "gaze")
            and 1000 <= take.duration <= 4000
            and take.slots[0].pieces[0].part > 1
        ):
            return Choice(
                "听者",
                Focus(
                    role="listener", label=other.name, partner=person, context_id=other.timing_id
                ),
                "画外续声",
                "长句延续，切到邻近上一轮对手听话；原发言声不断，不指定听者情绪。",
            )
        if not take.back and any(c.kind == "breakdown" and c.field == "emotion" for c in take.cues):
            return Choice(
                "反应",
                Focus(role="speaker", label=person),
                audio,
                "当前片命中情绪转折，给说话人留出表演时间，不添加新动作。",
            )
        if other and not continuing and not take.cue("motion", "gaze"):
            if exchange == 0 and take.duration >= 1600 and not take.cue("conflict", "reveal"):
                return Choice(
                    "双人关系",
                    Focus(
                        role="pair", label=person, partner=other.name, context_id=other.timing_id
                    ),
                    audio,
                    "两人相邻接话，建议先同框交代关系；同场不等于站位已确认。",
                )
            return Choice(
                "反打",
                Focus(role="speaker", label=person, partner=other.name, context_id=other.timing_id),
                audio,
                "切回当前发言人，以前一轮现场对白为对手依据，不指定左右方向。",
            )
        return Choice(
            "发言",
            Focus(role="speaker", label=person),
            audio,
            "对白延续，回到发言人完成后半句。"
            if take.slots[0].pieces[0].part > 1
            else "让发言人留在画面里，台词和表演同步。",
        )
    if (
        take.cue("silence")
        and not take.cue("motion")
        and all(p.estimate.actions == 0 for slot in take.slots for p in slot.pieces)
    ):
        return Choice("留白", _space(take), audio, "原文写明停顿或静默，留住已有时间，不加对白。")
    if motion := take.cue("motion"):
        mover = take.related(motion, "actor")
        if mover or len({c.excerpt for c in take.cues if c.kind == "actor"}) > 1:
            actor = mover
    if actor:
        return Choice(
            "动作",
            Focus(role="actor", label=actor.excerpt),
            audio,
            "动作中直接出现同场已知姓名，围绕原文中的人物与动作取景。",
        )
    return Choice(
        "动作",
        Focus(role="action", label="当前动作"),
        audio,
        "跟随本片动作描述，不从称谓、出场表或上一场推断人物身份。",
    )
