"""Read the standalone SVG like a consumer: no graphics library, files or snapshots."""

from dataclasses import FrozenInstanceError, replace
from itertools import pairwise
from xml.etree.ElementTree import Element

import pytest
from defusedxml.ElementTree import fromstring

from jiang_theatre.grading.chart import ChartSample, render_chart

_SVG = "{http://www.w3.org/2000/svg}"
_FIRST = ChartSample(18, 10, 4, 59_900, 60_100, 95, 56, 0, True, False, False, False)
_SECOND = ChartSample(19, 10, 4, 60_100, 60_600, 8, 69, 11, False, False, False, True)
_THIRD = ChartSample(20, 11, 5, 60_600, 60_900, 21, 70, 100, True, True, True, False)


def _lines(svg: Element) -> dict[str, list[tuple[float, float]]]:
    lines = svg.findall(f".//{_SVG}polyline")
    assert len(lines) == 3
    assert len({line.get("stroke") for line in lines}) == 3
    assert len({line.get("stroke-dasharray") for line in lines}) == 3
    result = {}
    for line in lines:
        points = [pair.split(",") for pair in line.attrib["points"].split()]
        result[line.findtext(f"{_SVG}title", "")] = [(float(x), float(y)) for x, y in points]
    return result


def test_sample_contract_is_immutable_and_slotted() -> None:
    assert not hasattr(_FIRST, "__dict__")
    with pytest.raises(FrozenInstanceError):
        _FIRST.tension = 45  # type: ignore[misc]


def test_one_fragment_starts_at_the_baseline_and_ends_on_the_real_clock() -> None:
    single = replace(_FIRST, end_ms=59_901)
    svg = render_chart((single,), scene=3, title="站台")
    assert svg == render_chart((single,), scene=3, title="站台")
    root = fromstring(svg)
    assert root.tag == f"{_SVG}svg" and root.get("role") == "img"
    assert int(root.attrib["width"]) > int(root.attrib["height"])
    assert all(
        text in svg for text in ("场 3", "G4", "F18", "C10", "00:59.900", "00:59.901", "0.001 秒")
    )
    assert "含暗态" not in svg and "人工调节" not in svg and "强调" not in svg
    assert "32 / 28 / 16" in svg and "95 / 56 / 0" in svg
    assert _lines(root) == {
        "张力": [(144, 448), (1464, 196)],
        "压迫": [(144, 464), (1464, 352)],
        "亲密": [(144, 512), (1464, 576)],
    }


def test_piece_end_values_follow_durations_not_frame_or_group_numbers() -> None:
    svg = render_chart((_FIRST, _SECOND, _THIRD), scene=2, title="雨夜")
    root = fromstring(svg)
    # 200 ms : 500 ms : 300 ms, crossing a minute and then a group boundary.
    assert _lines(root) == {
        "张力": [(144, 448), (408, 196), (1068, 544), (1464, 492)],
        "压迫": [(144, 464), (408, 352), (1068, 300), (1464, 296)],
        "亲密": [(144, 512), (408, 576), (1068, 532), (1464, 176)],
    }
    for text in (
        "G4",
        "G5",
        "01:00.100",
        "01:00.600",
        "01:00.900",
        "峰值 2",
        "含暗态",
        "人工调节",
        "强调",
    ):
        assert text in svg
    assert "暗态标记为涉及黑场或主光待核的原文片，非持续时间" in svg
    assert "不是测光结果" in svg
    paths = [node.attrib["d"] for node in root.iter(f"{_SVG}path")]
    assert any("M1068 150v12" in d and "M408 150v12" not in d for d in paths)
    # Peak symbols sit on the maximum of the actual end values, including intimacy.
    assert any(d.startswith("M408 187l") for d in paths)
    assert any(d.startswith("M1464 167l") for d in paths)
    tracks = {p.get("id"): p.attrib["d"] for p in root.iter(f"{_SVG}path") if p.get("id")}
    assert tracks["dark"].startswith("M408 ") and tracks["dark"].endswith("H1068")
    assert tracks["manual"] != tracks["accent"]
    for lane in (tracks["manual"], tracks["accent"]):
        assert lane.startswith("M1068 ") and lane.endswith("H1464")


def test_title_is_bounded_xml_text_not_markup_or_an_external_resource() -> None:
    title = "\x00\udfff\uffff\ufffe\x0e<svg> & \"'\t\n海边🌄" + "剧" * 100_000
    svg = render_chart((_FIRST,), scene=10, title=title)
    root = fromstring(svg.encode("utf-8"))
    assert {e.tag.removeprefix(_SVG) for e in root.iter()} <= {
        "svg",
        "title",
        "desc",
        "g",
        "text",
        "rect",
        "path",
        "polyline",
    }
    assert "href=" not in svg and "url(" not in svg and "<svg>" not in svg
    assert "&lt;svg&gt; &amp; &quot;&#x27;" in svg
    assert "海边🌄" in svg and "…" in svg and len(svg) < 10_000
    assert "场 10 · 情绪曲线" in render_chart((_FIRST,), scene=10, title="\x00 \r\n")


def test_dense_scene_keeps_every_end_value_but_limits_overprinted_labels() -> None:
    samples = tuple(
        ChartSample(i, i, i, i - 1, i, i % 101, 4, 41, i % 2 == 0, False, True, False)
        for i in range(1, 10_001)
    )
    svg = render_chart(samples, scene=1, title="密集分组")
    root = fromstring(svg)
    lines = _lines(root)
    assert all(len(points) == 10_001 for points in lines.values())
    assert all(x1 < x2 for (x1, _), (x2, _) in pairwise(lines["张力"]))
    assert "峰值 5000" in svg and "F10000" in svg and "00:10.000" in svg
    labels = list(root.iter(f"{_SVG}text"))
    assert len(labels) < 70
    for prefix, minimum in (("G", 88), ("F", 150)):
        positions = [
            float(e.attrib["x"])
            for e in labels
            if (e.text or "").startswith(prefix) and e.get("text-anchor") == "middle"
        ]
        assert len(positions) > 1 and all(b - a >= minimum for a, b in pairwise(positions))


def test_one_millisecond_after_a_long_hold_has_a_visible_marker_inside_the_plot() -> None:
    a = replace(_FIRST, end_ms=86_400_000)
    b = replace(_SECOND, start_ms=a.end_ms, end_ms=a.end_ms + 1)
    root = fromstring(render_chart((a, b), scene=7, title="末尾切黑"))
    points = _lines(root)["压迫"]
    assert 0 < points[-1][0] - points[-2][0] < 0.001
    assert "1440:00.001" in "".join(root.itertext())
    lane = root.find(".//*[@id='dark']")
    assert (
        lane is not None
        and lane.attrib["d"].startswith("M1463 ")
        and lane.attrib["d"].endswith("H1464")
    )


@pytest.mark.parametrize(
    ("samples", "message"),
    [
        ((), "空场"),
        ((replace(_FIRST, start_ms=-1),), "时码"),
        ((replace(_FIRST, end_ms=_FIRST.start_ms),), "时码"),
        ((_FIRST, _THIRD), "时码"),
        ((_SECOND, _FIRST), "时码"),
        ((replace(_FIRST, pressure=101),), "三轴"),
        ((replace(_FIRST, intimacy=-1),), "三轴"),
        ((replace(_FIRST, frame_id=0),), "编号"),
    ],
)
def test_invalid_input_cannot_fabricate_a_curve(
    samples: tuple[ChartSample, ...], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        render_chart(samples, scene=1, title="场头")
    with pytest.raises(ValueError, match="场次"):
        render_chart((_FIRST,), scene=0, title="场头")
