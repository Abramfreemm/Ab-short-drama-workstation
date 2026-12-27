"""Narrative-driven, physically motivated lighting decisions."""

from __future__ import annotations

import re
from dataclasses import dataclass

from jiang_theatre.models import LightingDesign, Scene, SourceLine


@dataclass(frozen=True)
class _Beat:
    name: str
    pattern: re.Pattern[str]
    tension: int
    pressure: int
    intimacy: int


_BEATS = (
    _Beat(
        "冲突爆点",
        re.compile(r"吼|怒吼|咆哮|滚开|闭嘴|杀了|拍桌|砸|摔|掀|掐|滚出去|别碰我"),
        36,
        20,
        -8,
    ),
    _Beat(
        "身份反转",
        re.compile(r"其实|原来|竟然|居然|没想到|是我|不是我|当年|真名|身份|骗了"),
        28,
        8,
        0,
    ),
    _Beat("冲突升级", re.compile(r"你敢|别逼我|我警告|最后一次|凭什么|休想|威胁|奉陪"), 24, 16, -4),
    _Beat("真相揭示", re.compile(r"秘密|隐情|真相|证据|交代|承认|揭穿|对质|签字"), 20, 12, 2),
    _Beat(
        "情绪崩溃", re.compile(r"崩溃|撑不住|为什么是我|我错了|对不起|别走|求你|求您"), 16, 10, 8
    ),
    _Beat("悬念收束", re.compile(r"等着|迟早|不会放过|记住我今天|看着吧|好自为之"), 12, 14, 0),
    _Beat(
        "亲密温情",
        re.compile(r"别怕|没事的|我在|辛苦|陪你|喜欢|想你|爱你|谢谢|你放心|照顾"),
        -16,
        -14,
        32,
    ),
    _Beat("和解释怀", re.compile(r"原谅|没关系|过去了|放下|重新开始|和解|不怪你"), -12, -12, 24),
)
_EMOTION_HINTS = (
    (re.compile(r"低声|压着嗓子|沉声|轻声"), 6, 10, 4),
    (re.compile(r"冷冷|面无表情|漠然|平静"), 8, 12, -6),
    (re.compile(r"哽咽|含泪|哭"), 10, 6, 10),
    (re.compile(r"颤抖|哆嗦|发抖"), 14, 8, 2),
    (re.compile(r"笑|笑道|笑着"), -8, -10, 16),
)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _motivation(scene: Scene) -> str:
    location = scene.location
    if re.search(r"办公室|写字楼|公司|会议室|集团|前台", location):
        if scene.time_of_day == "夜":
            return "格栅灯与显示器冷光为主，门缝走廊灯勾出轮廓，窗外城市光只作背景"
        return "落地窗天光为主，百叶形成条状明暗，室内补光保持低位"
    if re.search(r"医院|病房|诊所|手术|急救", location):
        return "高侧窗或荧光灯提供冷白主光，走廊灯带拉开前后层次"
    if re.search(r"车库|地下|停车场", location):
        return "顶部车道灯与车灯构成明确动机，暗部保留纵深，不额外添加无来源轮廓光"
    if re.search(r"家|客厅|卧室|公寓|别墅", location):
        return "窗外天光或室内实景灯为主光，保持同场光源方向一致"
    if scene.interior is False:
        return "天空与路面反射构成自然主光，夜戏仅使用街灯、车灯等画面内可解释光源"
    return "以场景窗、灯、屏幕或火光为唯一主光动机，同场保持方向和色温连续"


def design_lighting(lines: tuple[SourceLine, ...], scene: Scene) -> LightingDesign:
    text = "｜".join(line.text for line in lines)
    emotions = "｜".join(line.emotion or "" for line in lines)
    all_text = text + "｜" + emotions
    tension, pressure, intimacy = 32, 28, 16
    signals: list[str] = []
    best_name = ""
    best_score = -1
    for beat in _BEATS:
        hits = len(beat.pattern.findall(all_text))
        if not hits:
            continue
        tension += beat.tension
        pressure += beat.pressure
        intimacy += beat.intimacy
        signals.append(beat.name)
        score = hits * 100 + abs(beat.tension) + abs(beat.pressure)
        if score > best_score:
            best_name, best_score = beat.name, score
    if not signals:
        best_name = "中性铺陈"
        signals.append(best_name)

    bangs = len(re.findall(r"[！!]", text))
    questions = len(re.findall(r"[？?]", text))
    tension += min(24, bangs * 7) + min(10, questions * 3)
    pressure += min(14, bangs * 4) + min(12, questions * 4)
    dialogues = [line for line in lines if line.kind == "dialogue"]
    speakers = {line.speaker for line in dialogues if line.speaker}
    if len(speakers) >= 2 and len(dialogues) >= 4:
        tension += 6
    if not dialogues:
        tension -= 10
        pressure -= 8
    for emotion in emotions.split("｜"):
        for pattern, tz, pr, im in _EMOTION_HINTS:
            if pattern.search(emotion):
                tension += tz
                pressure += pr
                intimacy += im

    tension = int(_clamp(tension, 0, 100))
    pressure = int(_clamp(pressure, 0, 100))
    intimacy = int(_clamp(intimacy, 0, 100))
    base_temperature = {"晨": 4800, "日": 5600, "黄昏": 3600, "夜": 4300}[scene.time_of_day]
    temperature = int(_clamp(base_temperature + intimacy * 6 - tension * 4, 2400, 7500))
    return LightingDesign(
        beat=best_name,
        signals=tuple(signals),
        tension=tension,
        pressure=pressure,
        intimacy=intimacy,
        light_ratio=round(_clamp(2 + tension / 10, 2, 12), 1),
        color_temperature=temperature,
        darkness=round(
            _clamp(0.22 + pressure / 220 + (0.08 if scene.time_of_day == "夜" else 0), 0.15, 0.85),
            2,
        ),
        shadow_softness=round(_clamp(0.9 - pressure / 140 + intimacy / 300, 0.15, 0.95), 2),
        motivation=_motivation(scene),
    )
