"""A deterministic camera pass over intact timing slots. No shot content is rewritten."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TypeVar

from jiang_theatre.camera.contracts import Angle, CameraOptions, CameraShot, Move, Size
from jiang_theatre.camera.coverage import Choice, Conversation, Take, choose_subject, takes
from jiang_theatre.camera.cues import scan_cues
from jiang_theatre.pacing import stable_int
from jiang_theatre.timing import TimingPlan

_SCALES: tuple[Size, ...] = ("大远景", "远景", "全景", "中景", "近景", "特写", "大特写")
_T = TypeVar("_T")


@dataclass(frozen=True, slots=True)
class Picker:
    """The variant only rotates within the admissible designs for this source slot."""

    seed: str
    variant: int
    take: Take

    def select(self, kind: str, values: tuple[_T, ...]) -> _T:
        cycle, offset = divmod(self.variant - 1, len(values))
        key = stable_int(
            self.seed, self.take.episode, self.take.scene, self.take.first, kind, cycle
        )
        return values[(key + offset) % len(values)]


def _sizes(take: Take, choice: Choice) -> tuple[tuple[Size, ...], str]:
    if take.opening and choice.purpose not in ("道具", "细节", "反应", "留白"):
        if take.onsite:
            return ("中景", "全景"), "首句保留发言人与现场的相对尺度"
        if take.cue("scale") and take.duration >= 2400:
            return ("大远景", "远景"), "以较宽视野交代场地尺度"
        return ("全景", "远景"), "建立本场的空间范围"
    if choice.purpose in ("道具", "细节"):
        if take.cue("interaction", "conflict", "detail"):
            return ("特写", "大特写"), "保留接触点或关键局部，避免背景分散注意"
        return ("特写", "近景"), "使物件轮廓和局部关系可辨"
    if choice.purpose == "反应":
        return ("近景", "特写"), "给表情或反应动作留出可读空间"
    if choice.purpose == "双人关系":
        return ("中景", "全景"), "两位现场发言者同框，保持相对位置可读"
    if choice.purpose == "听者":
        return ("近景", "中景"), "保留听者视线，不替听者添加台词"
    if choice.purpose in ("画外音", "远端对白", "留白", "未署名", "声源切换"):
        return ("中景", "全景"), "以现场空间承接声音或静默，不指定口型"
    if take.back:
        return ("中景", "全景"), "保留朝向和身体轮廓，不展示正脸"
    if take.cue("motion", "entry", "exit", "group"):
        return ("全景", "中景"), "保留运动余量和动作落点"
    if take.cue("conflict", "decision", "reveal", "breakdown", "secret", "discovery"):
        return ("近景", "特写"), "在本片的剧情转折处收紧画面"
    if take.cue("tender") or take.slots[0].pieces[0].estimate.delivery in ("quiet", "choked"):
        return ("近景", "特写"), "让轻声或情绪表达落在表演细节上"
    if take.onsite:
        return ("中景", "近景"), "交代发言人的表演与视线"
    return ("中景", "全景"), "保留动作过程及必要的周围环境"


def _angles(take: Take, choice: Choice) -> tuple[tuple[Angle, ...], str]:
    if take.back and choice.focus.role == "speaker":
        return ("背面",), "遵守背对镜头的原括注"
    if choice.purpose == "道具":
        prop = take.cue("interaction") or take.cue("prop")
        gaze = take.related(prop, "gaze") if prop else None
        if gaze and (take.related(gaze, "actor") or (gaze.field == "emotion" and take.onsite)):
            return ("主观",), "同一短句有观察者、注视动作和目标，沿视线看物件"
        return ("俯拍", "侧面"), "用斜侧或上方视角看清物件"
    if choice.purpose == "细节":
        return ("侧面", "俯拍"), "避开主动作的遮挡"
    if choice.focus.role in ("speaker", "actor"):
        directions = {
            c.excerpt
            for c in take.cues
            if c.kind in ("detail", "gaze")
            and (
                (c.field == "emotion" and choice.focus.role == "speaker")
                or (
                    choice.focus.role == "actor"
                    and (actor := take.related(c, "actor"))
                    and actor.excerpt == choice.focus.label
                )
            )
        }
        if "居高临下" in directions or "俯视" in directions:
            return ("仰拍",), "由低位承接人物向下的视线"
        if "抬头" in directions or "仰望" in directions:
            return ("俯拍",), "由较高机位接住人物抬起的视线"
    if choice.purpose == "反打":
        # A very short reply does not have room to establish a foreground shoulder.
        if take.duration >= 1500:
            return ("过肩",), "以同场对手的肩部作前景，焦点留在接话人"
        return ("平视", "侧面"), "短促接话，直接看当前发言人"
    if choice.purpose == "双人关系":
        return ("侧面", "平视"), "一次看清两位对手的关系"
    if choice.purpose == "反应":
        return ("平视", "侧面"), "让表演变化可见"
    if take.opening and not take.onsite:
        return ("平视", "俯拍"), "先给空间参照"
    return ("平视", "侧面"), "不预设人物高低或越轴位置"


def _compose(
    take: Take, choice: Choice, picker: Picker, previous: CameraShot | None
) -> tuple[Size, Angle, str]:
    sizes, frame = _sizes(take, choice)
    angles, view = _angles(take, choice)
    size = picker.select("size", sizes)
    angle = picker.select("angle", angles)
    continuity = ""
    same = (
        previous
        and previous.focus.label == choice.focus.label
        and (
            previous.focus.role == choice.focus.role
            or {previous.focus.role, choice.focus.role} <= {"speaker", "actor", "listener"}
        )
    )
    if same and previous:
        if angle == previous.angle and len(angles) > 1:
            angle = next(a for a in angles if a != previous.angle)
            continuity = "；同一主体续镜改用另一机位"
        elif angle == previous.angle:
            size = max(sizes, key=lambda x: abs(_SCALES.index(x) - _SCALES.index(previous.size)))
            continuity = "；保留必要机位，改变取景范围"
    if angle == "过肩" and size == "特写":
        size = "近景"
    return size, angle, f"{size}、{angle}：{frame}，{view}{continuity}。"


def _move(
    take: Take, choice: Choice, angle: Angle, picker: Picker, previous: CameraShot | None, used: int
) -> tuple[Move, str]:
    if take.duration < 1800:
        return "固定", "镜长不足 1.8 秒，固定机位以免运动未完成就切断。"
    if choice.purpose in ("留白", "未署名", "远端对白", "画外音", "声源切换") or angle == "主观":
        return "固定", "声音、停顿或视线已给出关注点，固定观察。"
    if take.last or take.cue("closure"):
        return "固定", "在场尾或收束处稳住构图，等动作或声音结束。"
    if used >= 2:
        return "固定", "本段已安排两次运镜，余下镜头保持稳定。"
    if previous and previous.movement != "固定":
        return (
            "固定",
            f"前镜 C{previous.shot_id} 已用{previous.movement}，本镜固定，给观众一个稳定落点。",
        )
    if choice.purpose in ("反应", "细节", "道具"):
        return "固定", "落在可见表情或局部动作，不用镜头运动盖过细节。"
    if (motion := take.cue("motion")) and choice.focus.role in (
        "action",
        "actor",
        "speaker",
        "environment",
    ):
        mover = take.related(motion, "actor")
        if (
            mover
            and choice.focus.role in ("actor", "speaker")
            and mover.excerpt != choice.focus.label
        ):
            return "固定", "位移属于另一人物，不把其动作套在画面主体上。"
        return "跟拍", "本片存在可见位移，随动作移动，不改变原文方向。"
    if take.duration < 2400:
        return "固定", "没有足够时间完成平缓的移动，固定构图。"
    if take.opening and not take.onsite:
        if take.cue("scale", "group"):
            move = picker.select("space", ("横移", "后拉"))
            return ("横移" if move == "横移" else "后拉"), "利用场景尺度或群像线索，逐步交代空间。"
        return "固定", "以稳定的建立镜头交代环境。"
    if (
        previous
        and previous.purpose in ("道具", "细节")
        and previous.speaker == take.speaker
        and choice.focus.role == "speaker"
        and take.slots[0].pieces[0].part > 1
        and any(c.kind in ("conflict", "reveal", "decision") for c in previous.cues)
    ):
        return "缓推", f"承接 C{previous.shot_id} 的局部动作，回到同一发言人，用缓推落在后半句。"
    if (
        choice.purpose == "双人关系"
        and take.duration >= 4200
        and take.cue("conflict", "tender", "decision")
    ):
        return "小弧环绕", "双人关系和节拍同时明确，长镜允许小幅绕行；方向需站位复核。"
    if (
        take.cue("reveal", "conflict", "decision", "breakdown", "secret", "discovery")
        and choice.focus.role == "speaker"
    ):
        return "缓推", "台词或括注在此处发生转折，缓推集中注意。"
    if choice.purpose == "双人关系" and take.duration >= 3000:
        return "后拉", "适当拉开范围，在同一构图中交代两人。"
    if choice.purpose == "动作" and take.duration >= 3200 and take.cue("group"):
        return "横移", "群体动作需要横向展开，避免遮挡。"
    return "固定", "没有新的运动依据，优先保留稳定构图。"


def direct(timing: TimingPlan, options: CameraOptions) -> tuple[CameraShot, ...]:
    by_id = scan_cues(timing)
    seed = options.seed or timing.beats.options.seed
    dialogue = Conversation()
    shots: list[CameraShot] = []
    exchange = movements = 0
    previous: CameraShot | None = None
    for take in takes(timing, options, by_id):
        if take.opening:
            previous = None
        if not previous or previous.segment_id != take.segment:
            movements = 0
        partner, continuing = dialogue.update(take)
        if partner is None:
            exchange = 0
        if continuing and previous and previous.audio != "同期":
            # Return from the insert to the speaker before proposing a listener cut.
            partner = None
        choice = choose_subject(take, partner, continuing, exchange)
        if partner and not continuing:
            exchange += 1
        picker = Picker(seed, options.variant, take)
        size, angle, composition = _compose(take, choice, picker, previous)
        movement, move_reason = _move(take, choice, angle, picker, previous, movements)
        movements += int(movement != "固定")
        reasons = [choice.why, composition, move_reason]
        if len(take.slots) > 1:
            reasons.append("同段同单元连续内容合为长镜，保留各排时片的原文和起止点。")
        shot = CameraShot(
            shot_id=len(shots) + 1,
            episode=take.episode,
            scene=take.scene,
            segment_id=take.segment,
            timing_ids=tuple(t.shot_id for t in take.slots),
            source_lines=tuple(row.source_line for row in take.rows),
            start_ms=take.slots[0].start_ms,
            end_ms=take.slots[-1].end_ms,
            establishing=take.opening,
            purpose=choice.purpose,
            focus=choice.focus,
            speaker=take.speaker,
            audio=choice.audio,
            size=size,
            angle=angle,
            movement=movement,
            cues=take.cues,
            reasons=tuple(reasons),
        )
        shots.append(shot)
        previous = shot
    return tuple(shots)
