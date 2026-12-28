"""Reusable visual preferences, independent of script, camera and lighting decisions."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Literal, Self

from pydantic import ConfigDict, Field, field_validator, model_validator

from jiang_theatre.camera.contracts import Role, Size
from jiang_theatre.models import ContractModel
from jiang_theatre.provenance import digest

Medium = Literal["live", "cel", "cg"]
Hex = Annotated[str, Field(strict=True, pattern=r"^#[0-9A-F]{6}$")]
Treatment = Literal["color", "monochrome"]
Contrast = Literal["soft", "balanced", "bold"]
Texture = Literal["clean", "grain", "ink", "flat", "pbr"]
Depth = Literal["layered", "selective", "deep"]

# One table controls both texture compatibility and the visual recommendation.
_MATERIAL: dict[tuple[Medium, Texture], str] = {
    ("live", "clean"): "保留实拍的自然纹理",
    ("live", "grain"): "胶片细颗粒不盖过原有纹理",
    ("cel", "clean"): "二维线条保持干净连贯",
    ("cel", "ink"): "以水墨笔触的干湿疏密塑形",
    ("cel", "flat"): "用清晰线条界定平涂块面",
    ("cg", "clean"): "用简洁的面转折交代体积",
    ("cg", "pbr"): "用表面粗糙度的差异区分材质",
}


class StyleProfile(ContractModel):
    """An ordered palette of primary, secondary and accent references, not recoloring rules."""

    model_config = ConfigDict(revalidate_instances="always", hide_input_in_errors=True)
    kind: Literal["jiang-theatre-style-profile"] = "jiang-theatre-style-profile"
    schema_version: Literal["1.0"] = "1.0"
    name: str = Field(
        strict=True,
        min_length=1,
        max_length=32,
        pattern=r"^[\u3400-\u4DBF\u4E00-\u9FFFA-Za-z0-9]+(?: [\u3400-\u4DBF\u4E00-\u9FFFA-Za-z0-9]+)*$",
    )
    medium: Medium
    palette: tuple[Hex, Hex, Hex]
    treatment: Treatment
    contrast: Contrast
    texture: Texture
    depth: Depth

    @field_validator("palette", mode="before")
    @classmethod
    def ordered(cls, value: object) -> object:
        if not isinstance(value, (tuple, list)):
            raise ValueError("请按主色、辅色、强调色的顺序提供色板")
        return value

    @model_validator(mode="after")
    def compatible(self) -> Self:
        if (self.medium, self.texture) not in _MATERIAL:
            raise ValueError("画面媒介与材质不匹配")
        if len(set(self.palette)) != 3:
            raise ValueError("主色、辅色和强调色不能重复")
        if self.treatment == "monochrome" and any(
            not (c[1:3] == c[3:5] == c[5:7]) for c in self.palette
        ):
            raise ValueError("黑白风格只能使用灰阶色板")
        return self

    @property
    def fingerprint(self) -> str:
        snapshot = StyleProfile.model_validate(self)
        return digest("style-profile/1.0\n" + snapshot.model_dump_json())


PRESETS: Mapping[str, StyleProfile] = MappingProxyType(
    {
        "urban": StyleProfile(
            name="都市电影感",
            medium="live",
            palette=("#344955", "#A3B5B4", "#D99962"),
            treatment="color",
            contrast="balanced",
            texture="clean",
            depth="layered",
        ),
        "realism": StyleProfile(
            name="自然写实",
            medium="live",
            palette=("#635D50", "#C9C2AF", "#768567"),
            treatment="color",
            contrast="balanced",
            texture="clean",
            depth="deep",
        ),
        "noir": StyleProfile(
            name="高反差悬疑",
            medium="live",
            palette=("#101A2B", "#426970", "#C84A3B"),
            treatment="color",
            contrast="bold",
            texture="clean",
            depth="selective",
        ),
        "oriental": StyleProfile(
            name="含蓄写实",
            medium="live",
            palette=("#56655B", "#DDD4BA", "#9C5948"),
            treatment="color",
            contrast="soft",
            texture="grain",
            depth="deep",
        ),
        "cel": StyleProfile(
            name="二维国漫",
            medium="cel",
            palette=("#233C71", "#E9D3AD", "#DF513B"),
            treatment="color",
            contrast="bold",
            texture="flat",
            depth="layered",
        ),
        "cg": StyleProfile(
            name="三维电影",
            medium="cg",
            palette=("#23364D", "#70999B", "#EBB35F"),
            treatment="color",
            contrast="balanced",
            texture="pbr",
            depth="deep",
        ),
        "retro": StyleProfile(
            name="复古港片",
            medium="live",
            palette=("#235452", "#E0AE65", "#AB3831"),
            treatment="color",
            contrast="balanced",
            texture="grain",
            depth="layered",
        ),
        "ink": StyleProfile(
            name="暗调水墨",
            medium="cel",
            palette=("#182023", "#65726B", "#A74E3B"),
            treatment="color",
            contrast="bold",
            texture="ink",
            depth="layered",
        ),
        "mono": StyleProfile(
            name="黑白电影",
            medium="live",
            palette=("#202020", "#888888", "#EEEEEE"),
            treatment="monochrome",
            contrast="bold",
            texture="grain",
            depth="selective",
        ),
    }
)


def preset(key: str) -> StyleProfile:
    try:
        return PRESETS[key]
    except KeyError:
        raise ValueError("未知视觉风格预设") from None


_ASSET_STYLES = {
    "都市电影感": "urban",
    "urban_cine": "urban",
    "hk_retro": "retro",
    "guofeng_dark": "ink",
    "cel_comic": "cel",
}


def from_asset_style(value: str) -> StyleProfile | None:
    """Match only the legacy pack renderer's built-ins; custom prose has no implied style."""
    key = _ASSET_STYLES.get(value)
    return preset(key) if key is not None else None


_DEPTH: dict[Depth, str] = {
    "layered": "依画内前后关系分层",
    "selective": "次要区域少铺细节",
    "deep": "远近轮廓都要可辨",
}
_SIZE: dict[Size, str] = {
    "大远景": "先读空间的大轮廓",
    "远景": "以疏密区分大块形体",
    "全景": "保持各部分的相对尺度",
    "中景": "收敛画面边缘的杂纹",
    "近景": "留住形体转折处的质感",
    "特写": "细纹不抢局部轮廓",
    "大特写": "让微小纹理的走向可辨",
}
_ROLE: dict[Role, str] = {
    "speaker": "突出发言者的轮廓",
    "listener": "以听者为画面重心",
    "pair": "让两人之间的距离清楚可读",
    "actor": "人物外形与周围分明",
    "prop": "突出物件的识别特征",
    "detail": "让关键细部的边界清晰可辨",
    "environment": "保留空间边界与留白",
    "action": "让动作范围清楚可辨",
    "anonymous": "沿用画内重心与留白",
}


def expression(profile: StyleProfile, *, size: Size, role: Role) -> str:
    """Describe only the surface and visual hierarchy of the given framing and subject."""
    profile = StyleProfile.model_validate(profile)
    if size not in _SIZE or role not in _ROLE:
        raise ValueError("未知景别或画面主体类型")
    material = _MATERIAL[profile.medium, profile.texture]
    return f"{material}，{_DEPTH[profile.depth]}；{_SIZE[size]}，{_ROLE[role]}。"
