"""Reusable style snapshots must not import script facts or direct performance."""

from __future__ import annotations

from itertools import product
from typing import cast, get_args

import pytest
from pydantic import ValidationError

from jiang_theatre.camera.contracts import Role, Size
from jiang_theatre.provenance import digest
from jiang_theatre.visual.profiles import (
    PRESETS,
    Medium,
    StyleProfile,
    Texture,
    expression,
    from_asset_style,
    preset,
)


def custom(**patch: object) -> StyleProfile:
    return StyleProfile.model_validate({**preset("urban").model_dump(), **patch})


def test_presets_are_read_only_and_valid_as_standalone_snapshots() -> None:
    assert set(PRESETS) == {
        "urban",
        "realism",
        "noir",
        "oriental",
        "cel",
        "cg",
        "retro",
        "ink",
        "mono",
    }
    assert len({p.fingerprint for p in PRESETS.values()}) == 9
    for key, p in PRESETS.items():
        assert preset(key) == StyleProfile.model_validate_json(p.model_dump_json())
        assert p.kind == "jiang-theatre-style-profile" and p.schema_version == "1.0"
        assert p.fingerprint == digest("style-profile/1.0\n" + p.model_dump_json())
    assert preset("urban").name == "都市电影感"
    assert preset("oriental").contrast == "soft"
    assert preset("noir").contrast == "bold" and preset("noir").treatment == "color"
    assert preset("mono").treatment == "monochrome"
    assert preset("cg").texture == "pbr"
    assert preset("cel").texture == "flat"
    assert preset("retro").texture == "grain"
    assert preset("ink").texture == "ink"
    with pytest.raises(TypeError):
        cast(dict[str, StyleProfile], PRESETS)["urban"] = preset("mono")
    with pytest.raises(ValidationError, match="frozen"):
        preset("urban").name = "覆盖内置风格"


def test_fingerprint_covers_every_preference_but_not_input_key_order() -> None:
    p = custom(name="沪上 Kino 2", palette=["#A7A7A7", "#FFFFFF", "#000000"])
    assert p.palette == ("#A7A7A7", "#FFFFFF", "#000000")
    data = p.model_dump(mode="json")
    assert "fingerprint" not in data
    assert StyleProfile.model_validate(dict(reversed(data.items()))).fingerprint == p.fingerprint
    changes = {
        "name": "沪上 Kino 3",
        "palette": p.palette[::-1],
        "medium": "cg",
        "treatment": "monochrome",
        "contrast": "soft",
        "texture": "grain",
        "depth": "deep",
    }
    assert data.keys() == changes.keys() | {"kind", "schema_version"}
    for field, value in changes.items():
        other = StyleProfile.model_validate({**data, field: value})
        assert other.fingerprint != p.fingerprint


@pytest.mark.parametrize(
    "name",
    [
        "",
        " ",
        "片" * 33,
        " 空格",
        "尾 ",
        "甲\t乙",
        "甲\n",
        "甲\r乙",
        "甲\u2028乙",
        "甲\u200b乙",
        "<script>",
        "${text}",
        "@图1",
        "https://example.org",
        "../风格",
        r"D:\风格",
        "场1：对白",
        "urban_cine",
        42,
        b"urban",
    ],
)
def test_name_is_a_short_label_not_a_path_script_or_template(name: object) -> None:
    with pytest.raises(ValidationError):
        custom(name=name)


@pytest.mark.parametrize(
    "patch",
    [
        {"kind": "style"},
        {"schema_version": "1.1"},
        {"source_line": 1},
        {"url": "file://x"},
        {"medium": "real"},
        {"treatment": "mono"},
        {"texture": "paper"},
        {"depth": "shallow"},
        {"contrast": "high"},
    ],
)
def test_invalid_or_script_bound_fields_fail_even_on_unchecked_copy(
    patch: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        custom(**patch)
    forged = preset("urban").model_copy(update=patch)
    with pytest.raises(ValidationError):
        StyleProfile.model_validate(forged)
    with pytest.raises(ValidationError):
        _ = forged.fingerprint
    with pytest.raises(ValidationError):
        expression(forged, size="近景", role="listener")


@pytest.mark.parametrize(
    "invalid",
    ["#fFBBAA", "#FFF", "AABBCC", "#AABBCCDD", "#GGFFAA", "#FFBB00\n", b"#AABBCC", 123],
)
def test_each_swatch_must_be_strict_uppercase_rgb(invalid: object) -> None:
    for position in range(3):
        swatches: list[object] = list(preset("urban").palette)
        swatches[position] = invalid
        with pytest.raises(ValidationError):
            custom(palette=swatches)


def test_palette_has_three_distinct_ordered_values_and_monochrome_requires_equal_channels() -> None:
    a, b, c = preset("mono").palette
    for bad in ((a, b), (a, b, c, a), (a, b, a), {a, b, c}):
        with pytest.raises(ValidationError):
            custom(palette=bad)
    for color in ("#FFFF00", "#00FFFF", "#FF00FF"):
        for swatches in ((color, b, c), (a, color, c), (a, b, color)):
            with pytest.raises(ValidationError, match="灰阶"):
                custom(palette=swatches, treatment="monochrome")


def test_texture_compatibility_for_every_medium() -> None:
    allowed = {"live": {"clean", "grain"}, "cel": {"clean", "ink", "flat"}, "cg": {"clean", "pbr"}}
    for medium, texture in product(get_args(Medium), get_args(Texture)):
        if texture in allowed[medium]:
            p = custom(medium=medium, texture=texture)
            assert expression(p, size="特写", role="prop")
        else:
            with pytest.raises(ValidationError, match="材质"):
                custom(medium=medium, texture=texture)


def test_legacy_names_are_exact_and_separate_from_preset_keys() -> None:
    for source, key in {
        "都市电影感": "urban",
        "urban_cine": "urban",
        "hk_retro": "retro",
        "guofeng_dark": "ink",
        "cel_comic": "cel",
    }.items():
        assert from_asset_style(source) == preset(key)
        with pytest.raises(ValueError, match="预设"):
            preset(source)
    for unknown in ("", "urban", "HK_RETRO", "都市电影感 ", "复古港片风", "自定 cel_comic"):
        assert from_asset_style(unknown) is None


def test_expression_adapts_to_existing_frame_without_directing_action_or_light() -> None:
    for p in PRESETS.values():
        for size, role in product(get_args(Size), get_args(Role)):
            note = expression(p, size=size, role=role)
            assert 0 < len(note) <= 64 and note.endswith("。")
            assert not any(
                s in note for s in ("#", "色", "反差", "光", "灯", "眼", "嘴", "转身", "推镜")
            )
    p = preset("urban")
    listener = expression(p, size="特写", role="listener")
    assert "听者" in listener and "发言者" not in listener
    assert listener != expression(p, size="全景", role="listener")
    assert listener != expression(p, size="特写", role="environment")
    assert listener != expression(custom(depth="deep"), size="特写", role="listener")
    assert listener != expression(custom(texture="grain"), size="特写", role="listener")
    unrelated = custom(
        name="不入镜的词", palette=preset("mono").palette, treatment="monochrome", contrast="soft"
    )
    assert listener == expression(unrelated, size="特写", role="listener")
    with pytest.raises(ValueError):
        expression(p, size=cast(Size, "半身"), role="speaker")
    with pytest.raises(ValueError):
        expression(p, size="近景", role=cast(Role, "unknown"))
