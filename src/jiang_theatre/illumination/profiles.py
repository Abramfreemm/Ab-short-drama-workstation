"""Conservative set-lighting proposals. No dialogue sentiment, style or beat grades in 4A."""

from __future__ import annotations

import re
from dataclasses import dataclass

from jiang_theatre.illumination.contracts import Direction, Profile, Tone
from jiang_theatre.illumination.evidence import SourceKind, Space, TimeOfDay, Weather
from jiang_theatre.illumination.geometry import LightPlacement

NAMES: dict[SourceKind, str] = {
    "sun": "日光",
    "sky": "天光",
    "window": "窗光",
    "moon": "月光",
    "ceiling": "顶灯",
    "lamp": "台灯或落地灯",
    "street": "路灯",
    "headlights": "车灯",
    "neon": "霓虹",
    "screen": "屏幕或投影",
    "fire": "火光",
    "candle": "烛光",
    "flashlight": "手电筒",
    "practical": "现场灯",
}
MAINS = frozenset(("practical", "lamp", "ceiling", "street", "neon", "screen"))
CLOUD = frozenset(("雨", "阴", "雾", "雪", "雷雨"))

# Prefer specific spaces over substring matches such as 车 in 车库 or 候车室.
_LOCATIONS: tuple[tuple[Profile, str, Space | None], ...] = (
    ("车库", r"车库|地下停车场|地下车道|garage|parking (?:deck|structure)", None),
    ("站台", r"站台|候车|月台|车站|platform|station hall|waiting room", None),
    ("车厢", r"车内|车厢|驾驶室|机舱|船舱|列车内|\bcar\b|cabin|cockpit", "内"),
    ("医疗", r"病房|医院|诊所|急诊|手术室|护士站|hospital|ward|clinic", "内"),
    ("审讯", r"审讯|法庭|看守所|拘留室|interrogation|courtroom", "内"),
    ("教室", r"教室|自习室|图书馆|classroom|library", "内"),
    ("办公", r"办公室|写字楼|会议室|工位|前台|值班室|office|meeting room|boardroom", "内"),
    ("古建", r"宫殿|大殿|客栈|王府|古宅|palace|throne room", None),
    (
        "住宅",
        r"客厅|卧室|厨房|宿舍|公寓|房间|屋里|屋内|家里|living room|bedroom|kitchen|apartment",
        "内",
    ),
    ("餐饮", r"餐厅|饭店|酒馆|酒吧|咖啡|茶楼|restaurant|cafe|café|bar\b", "内"),
    ("商业", r"商场|展厅|大堂|电梯|酒店|lobby|mall|elevator", "内"),
    ("滨水", r"海滩|码头|河边|湖边|海边|江边|beach|pier|riverside", "外"),
    (
        "街道",
        r"街道|街头|马路|巷|广场|天桥|院外|停车场|路口|门外|street|alley|plaza|parking lot",
        "外",
    ),
)


def profile(header: str, space: Space | None) -> Profile:
    for name, pattern, expected in _LOCATIONS:
        if (not space or not expected or space == expected) and re.search(pattern, header, re.I):
            return name
    return "室内" if space == "内" else "室外" if space == "外" else "待定"


def suggested(
    profile: Profile, space: Space | None, time: TimeOfDay | None, weather: Weather | None
) -> SourceKind:
    if profile in ("车库", "审讯"):
        return "ceiling"
    if profile == "古建" and time == "夜":
        return "candle"
    if profile == "车厢":
        return "screen" if time == "夜" else "window"
    if profile == "医疗":
        return "ceiling"
    if space == "外" or profile in ("滨水", "街道"):
        if time == "夜":
            return "moon" if profile == "滨水" and weather not in CLOUD else "street"
        return "sky" if weather in CLOUD or not time else "sun"
    if time == "夜":
        if profile in ("餐饮", "住宅"):
            return "lamp"
        return "ceiling" if profile in ("办公", "商业", "教室", "站台") else "practical"
    if not time:
        return "practical"
    return "window" if space == "内" or profile not in ("待定", "站台") else "sky"


@dataclass(frozen=True, slots=True)
class Preset:
    kelvin: int
    azimuth: int
    elevation: int
    softness: int
    ratio: int


_TABLE: dict[SourceKind, Preset] = {
    "sun": Preset(5600, 145, 48, 24, 40),
    "sky": Preset(6500, 125, 62, 92, 18),
    "window": Preset(5600, 140, 32, 72, 30),
    "moon": Preset(6500, 135, 35, 54, 70),
    "ceiling": Preset(4300, 225, 72, 55, 32),
    "lamp": Preset(3000, 210, 24, 60, 42),
    "street": Preset(3800, 140, 60, 39, 55),
    "headlights": Preset(4900, 60, 8, 18, 70),
    "neon": Preset(4800, 5, 25, 52, 48),
    "screen": Preset(6200, 310, 10, 72, 42),
    "fire": Preset(2100, 215, 12, 48, 55),
    "candle": Preset(1900, 215, 8, 35, 60),
    "flashlight": Preset(5200, 30, 12, 15, 80),
    "practical": Preset(4200, 210, 38, 60, 32),
}


def lamp(
    key: SourceKind, location: Profile, time: TimeOfDay | None, weather: Weather | None
) -> Preset:
    p = _TABLE[key]
    if key in ("window", "sun", "sky"):
        if time == "夜":
            return Preset(5800, p.azimuth, 25, 74, 54)
        if weather in CLOUD:
            return Preset(6400, p.azimuth, p.elevation, 90, 18)
        if time in ("晨", "黄昏"):
            return Preset(4300 if time == "晨" else 3300, p.azimuth, 14, 52, 38)
    if key == "ceiling":
        if location == "医疗":
            return Preset(5000, 225, 74, 78, 22)
        if location == "审讯":
            return Preset(3800, 270, 80, 20, 72)
        if location == "车库":
            return Preset(4200, 115, 70, 32, 58)
        if location == "商业":
            return Preset(3600, 210, 60, 80, 28)
    if key == "lamp" and location == "餐饮":
        return Preset(2800, 195, 53, 64, 38)
    return p


def placement(p: Preset, direction: Direction | None) -> LightPlacement:
    axes = {"左": 180, "右": 0, "前": 270, "后": 90}
    return LightPlacement(
        azimuth=axes.get(direction or "", p.azimuth),
        elevation=90 if direction == "顶" else p.elevation,
    )


def temperature(p: Preset, tone: Tone | None) -> int:
    if tone == "冷":
        return max(p.kelvin, 5600)
    if tone == "暖":
        return min(p.kelvin, 3200)
    if tone == "中性":
        return 4300
    return p.kelvin


def guidance(
    location: Profile,
    time: TimeOfDay | None,
    space: Space | None,
    weather: Weather | None,
    key: SourceKind,
) -> tuple[str, str, int, int, int]:
    p = lamp(key, location, time, weather)
    ratio, softness = p.ratio, p.softness
    dark = 48 if time == "夜" else 33 if time in ("晨", "黄昏") else 25
    if key in ("candle", "fire", "flashlight"):
        dark = max(dark, 58)
    if location in ("车库", "审讯"):
        dark = max(dark, 46)
    fill = "用同一光源的近侧漫反射托住暗面；不另设无依据的轮廓光。"
    if key in ("screen", "fire", "flashlight", "candle"):
        fill = "仅保留该光源的近距离反射；允许远处自然落暗。"
    if key in ("sun", "sky") and space == "外":
        fill = "利用天空散射和地面回光保留脸部层次。"
    if weather in ("雨", "雷雨"):
        if space == "内" or location == "车库":
            note = "雨势只作用于可见的开口与环境层；不假设室内有雨、湿地或闪电。"
        else:
            note = "压住高光；如有湿地，让倒影沿实景光源延伸，不自行加闪电。"
        if space == "外":
            softness = min(96, softness + 10)
            ratio = max(12, ratio - 5)
    elif weather == "雪":
        note = "保护雪面高光，检查冷色反射是否污染肤色。"
        if space == "外":
            dark = max(10, dark - 10)
            ratio = max(12, ratio - 6)
    elif weather == "雾":
        note = "远景反差逐层收敛，不把景深衰减解释为新增灯位。"
    elif location == "车库":
        note = "按遮蔽空间控制背景明暗，不因外景标记假设顶上有直射阳光。"
    elif location == "医疗":
        note = "保持白色表面纹理和肤色分离，避免过亮。"
    elif location == "滨水":
        note = "把水面高亮控制在环境层，注意回光随观察方向变化。"
    elif key == "screen":
        note = "区分屏幕发光与图像内容；核对屏幕亮度及面部曝光。"
    elif key == "headlights":
        note = "车灯保持低角度，避免把车灯直射误作固定顶光。"
    elif time in ("晨", "黄昏") and key in ("sun", "window", "sky"):
        note = "低角度环境光保留空间纵深；镜头切换时保持世界光向。"
    else:
        note = "机位改变时重新判断画面左右，不随反打搬动光源。"
    return fill, note, ratio, softness, dark
