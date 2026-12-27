"""One forward pass over a set. Lighting events occur at source phrases, never at cuts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, cast

from jiang_theatre.illumination.contracts import (
    Direction,
    Emitter,
    IssueCode,
    LightIssue,
    LightState,
    ManualField,
    SceneLightEdit,
    Tone,
)
from jiang_theatre.illumination.evidence import Evidence, SourceKind, Space, TimeOfDay, Weather
from jiang_theatre.illumination.geometry import LightPlacement
from jiang_theatre.illumination.profiles import (
    MAINS,
    guidance,
    lamp,
    placement,
    profile,
    suggested,
    temperature,
)

Cue = tuple[int, Evidence]


@dataclass(slots=True)
class Origin:
    appeared: int | None = None
    color: Tone | None = None
    color_id: int | None = None
    side: Direction | None = None
    side_id: int | None = None
    switched: int | None = None


def _matches(side: Direction, mark: LightPlacement) -> bool:
    if side == "顶" or mark.elevation == 90:
        return side == "顶" and mark.elevation == 90
    if mark.point:
        return {
            "左": mark.point.x < 500,
            "右": mark.point.x > 500,
            "前": mark.point.y < 350,
            "后": mark.point.y > 350,
        }[side]
    center = {"左": 180, "右": 0, "前": 270, "后": 90}[side]
    return abs(((mark.azimuth or 0) - center + 180) % 360 - 180) <= 45


class SetLights:
    """Bounded scene-local state. A power cut is not proof of total darkness."""

    def __init__(self, scene: int, header: str, edit: SceneLightEdit | None) -> None:
        self.scene = scene
        self.header = header
        self.edit = edit
        self.time: TimeOfDay | None = None
        self.space: Space | None = None
        self.weather: Weather | None = None
        self.profile = profile(header, None)
        self.power: Literal["unknown", "on", "off"] = "unknown"
        self.blackout = False
        self.known: dict[SourceKind, Origin] = {}
        self.active: dict[SourceKind, None] = {}
        self.independent: set[SourceKind] = set()
        self.disabled: set[SourceKind] = set()
        self.signals: dict[str, int] = {}
        self.errors: dict[tuple[IssueCode, int | None, str], LightIssue] = {}
        self.frame: int | None = None
        self.used: set[ManualField] = set()
        self.deny_guess = False

    def flag(
        self, code: IssueCode, detail: str, eid: int | None = None, *, error: bool = False
    ) -> None:
        self.errors.setdefault(
            (code, eid, detail),
            LightIssue(
                code=code,
                detail=detail,
                scene=self.scene,
                frame_id=self.frame,
                evidence_id=eid,
                level="error" if error else "warning",
            ),
        )

    def start(self, items: tuple[Cue, ...]) -> None:
        for key in ("place", "time", "weather"):
            if len({e.value for _, e in items if e.kind == key}) > 1:
                self.flag("contradiction", f"场头的{key}不唯一；以下仅为待核方案。", error=True)
        self.observe(items)
        self.profile = profile(self.header, self.space)
        if not self.space:
            self.flag("unknown_space", "场头未明确内外景，保留未知，不据地点改写原件。")
        if not self.time:
            self.flag("unknown_time", "场头未明确时段，不沿用解析器的默认白天。")
        if self.profile == "车库" and self.space == "外":
            self.flag("underground", "原场头为外景，车库可能有顶棚；请核实实际开口。")

    def observe(self, items: tuple[Cue, ...]) -> None:
        for number, cue in items:
            kind, val, source = cue.kind, cue.value, cue.source
            if kind in ("time", "place", "weather", "power", "blackout"):
                self.signals[kind] = number
            if kind == "time":
                if self.time != val and self.time is not None and self.frame:
                    self.flag(
                        "contradiction", "场内时段明确改变，需复核是否为新场或时间跳切。", number
                    )
                if val == "夜" and self.time is not None and self.time != "夜":
                    # An earlier sunset is not an instruction for direct sun all night.
                    self.active.pop("sun", None)
                self.time = cast(TimeOfDay, val)
            elif kind == "place":
                self.space = cast(Space, val)
            elif kind == "weather":
                if self.weather and self.weather != val and self.frame:
                    self.flag("weather_change", "现场天气改变，核对反射和散射。", number)
                self.weather = cast(Weather, val)
            elif kind == "blackout":
                self.blackout = True
                self.deny_guess = True
                # Preserve the circuit's switch position through a blackout caused
                # by power loss. Other lights do not reappear when power returns.
                self.active = {
                    k: None
                    for k in self.active
                    if self.power == "off" and k in MAINS and k not in self.independent
                }
            elif kind == "power":
                self.power = "on" if val == "on" else "off"
                if val == "on":
                    self.blackout = False
                    # Restoring mains cannot reset a switch explicitly turned off.
                    if not any(key.startswith("off:") for key in self.signals):
                        self.deny_guess = False
                    self.signals.pop("blackout", None)
                else:
                    self.flag(
                        "mains_off", "停电关闭市电类建议，不等于所有自然光或独立光源消失。", number
                    )
            elif source is not None:
                history = self.known.setdefault(source, Origin())
                if kind == "source":
                    if any(
                        word in cue.excerpt.lower()
                        for word in (
                            "应急灯",
                            "油灯",
                            "灯笼",
                            "手机",
                            "phone screen",
                            "laptop",
                            "笔记本",
                        )
                    ):
                        self.independent.add(source)
                    else:
                        self.independent.discard(source)
                if kind == "side":
                    if history.side and history.side != val:
                        self.flag(
                            "ambiguous", "同类灯出现不同方位，核对是移动灯具还是第二盏灯。", number
                        )
                    history.side = cast(Direction, val)
                    history.side_id = number
                elif kind == "color":
                    history.color = cast(Tone, val)
                    history.color_id = number
                elif kind == "switch" and val == "off":
                    history.switched = number
                    if source == "practical" and not any(
                        word in cue.excerpt for word in ("灯笼", "走廊灯", "应急灯")
                    ):
                        candidates = [k for k in self.active if k in MAINS and k != "screen"]
                        if len(candidates) > 1:
                            self.flag(
                                "ambiguous",
                                "关灯未指明具体对象，多个实景灯待核。",
                                number,
                                error=True,
                            )
                            continue
                        if candidates:
                            source = candidates[0]
                            history = self.known[source]
                            history.switched = number
                        elif self.edit and self.edit.key and self.edit.key in MAINS:
                            source = self.edit.key
                        else:
                            proposal = suggested(self.profile, self.space, self.time, self.weather)
                            if proposal in MAINS:
                                source = proposal
                    self.disabled.add(source)
                    self.active.pop(source, None)
                    self.signals["off:" + source] = number
                    if not self.active and (
                        history.appeared
                        or source == suggested(self.profile, self.space, self.time, self.weather)
                        or (self.edit and self.edit.key == source)
                    ):
                        self.deny_guess = True
                elif kind in ("source", "switch"):
                    if kind == "source":
                        history.appeared = number
                    else:
                        history.switched = number
                    if val == "flicker":
                        self.flag(
                            "flicker",
                            "只标注闪动发生的原片，不虚构频率、亮度或精确触发帧。",
                            number,
                        )
                    self.disabled.discard(source)
                    self.signals.pop("off:" + source, None)
                    if self.power == "off" and source in MAINS and source not in self.independent:
                        # A switch and a noun from a single phrase describe one conflict.
                        if kind == "source" or not any(
                            e.kind == "source" and e.source == source for _, e in items
                        ):
                            self.flag(
                                "contradiction",
                                "停电后市电类灯具再次发光，需核对备用电源或复电依据。",
                                number,
                                error=True,
                            )
                    else:
                        self.blackout = False
                        self.signals.pop("blackout", None)
                    self.active[source] = None
            else:
                self.flag("ambiguous", "色调或光向未能对应具体光源，不据此移动灯位。", number)

    def _emitter(self, key: SourceKind) -> Emitter:
        history = self.known.get(key, Origin())
        p = lamp(key, self.profile, self.time, self.weather)
        chosen = self.edit if self.edit and self.edit.key == key else None
        mark = placement(p, history.side)
        kelvin = temperature(p, history.color)
        if chosen and chosen.placement:
            if history.side and not _matches(history.side, chosen.placement):
                self.flag(
                    "manual_conflict", "人工灯位与原文明确的光向相反。", history.side_id, error=True
                )
            mark = chosen.placement
        if chosen and chosen.kelvin:
            kelvin = chosen.kelvin
            if (
                (history.color == "暖" and kelvin > 4000)
                or (history.color == "冷" and kelvin < 5000)
                or (history.color == "中性" and not 3600 <= kelvin <= 5200)
            ):
                self.flag(
                    "manual_conflict", "人工色温与明示色调冲突。", history.color_id, error=True
                )
        if key == "sun" and self.time == "夜":
            self.flag(
                "sun_at_night",
                "夜场出现直射日光，核对时段或人工光源。",
                history.appeared,
                error=True,
            )
        return Emitter(
            source=key,
            basis="script" if key in self.active else "manual" if chosen else "proposal",
            placement=mark,
            placement_basis="manual"
            if chosen and chosen.placement
            else "side"
            if history.side
            else "rule",
            kelvin=kelvin,
            kelvin_basis="manual"
            if chosen and chosen.kelvin
            else "color"
            if history.color
            else "rule",
            color=history.color,
            direction=history.side,
            evidence=tuple(
                sorted(
                    {
                        i
                        for i in (
                            history.appeared,
                            history.switched,
                            history.color_id,
                            history.side_id,
                        )
                        if i
                    }
                )
            ),
        )

    def snapshot(self, number: int) -> LightState:
        edit = self.edit
        fallback = suggested(self.profile, self.space, self.time, self.weather)

        def allowed(k: SourceKind) -> bool:
            return k not in self.disabled and not (
                self.power == "off" and k in MAINS and k not in self.independent
            )

        keys = [key for key in self.active if allowed(key)]
        if self.blackout:
            keys = []
        elif (
            edit
            and edit.key
            and allowed(edit.key)
            and (edit.key in keys or (not self.deny_guess and edit.key not in self.known))
        ):
            keys = [edit.key, *(k for k in keys if k != edit.key)]
        elif not keys and not self.deny_guess and allowed(fallback) and fallback not in self.known:
            keys = [fallback]
        if not keys:
            if not self.blackout:
                self.flag("no_key", "没有可用的主光依据。保持低照度待核，不自动点亮新灯。")
            return LightState(
                state_id=number,
                scene=self.scene,
                time=self.time,
                space=self.space,
                weather=self.weather,
                power=self.power,
                mode="blackout" if self.blackout else "unlit",
                sources=(),
                dark_percent=100 if self.blackout else None,
                fill="不设置补光。",
                guidance="原文明确黑场，保留黑场。"
                if self.blackout
                else "未确定可用光源，不推断实际曝光。",
                evidence=tuple(sorted(self.signals.values())),
            )
        sources = tuple(self._emitter(k) for k in keys)
        main = keys[0]
        fill, hint, ratio, soft, dark = guidance(
            self.profile, self.time, self.space, self.weather, main
        )
        manual: list[ManualField] = []
        if edit:
            if main == edit.key:
                manual.append("key")
                if edit.placement:
                    manual.append("placement")
                if edit.kelvin:
                    manual.append("kelvin")
            if edit.ratio_tenths is not None:
                ratio = edit.ratio_tenths
                manual.append("ratio_tenths")
            if edit.softness is not None:
                soft = edit.softness
                manual.append("softness")
            if edit.dark_percent is not None:
                dark = edit.dark_percent
                manual.append("dark_percent")
        self.used.update(manual)
        return LightState(
            state_id=number,
            scene=self.scene,
            space=self.space,
            time=self.time,
            weather=self.weather,
            power=self.power,
            mode="lit",
            sources=sources,
            ratio_tenths=ratio,
            softness=soft,
            dark_percent=dark,
            fill=fill,
            guidance=hint,
            evidence=tuple(
                sorted(set(self.signals.values()).union(*(s.evidence for s in sources)))
            ),
            manual_fields=tuple(manual),
        )

    def finish(self) -> tuple[LightIssue, ...]:
        if self.edit and (not self.used or (self.edit.key and "key" not in self.used)):
            self.flag(
                "unused_key", "本场人工方案在全部阶段均不可用，需核对关灯、供电和黑场。", error=True
            )
        return tuple(self.errors.values())
