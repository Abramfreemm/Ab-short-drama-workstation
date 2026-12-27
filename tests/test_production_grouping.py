"""Exercise 3E cuts against real camera plans without resolving files or media."""

from dataclasses import FrozenInstanceError

import pytest
from pydantic import ValidationError

from jiang_theatre.camera.contracts import CameraOptions
from jiang_theatre.camera.plan import CameraPlan, build_camera_plan
from jiang_theatre.production.grouping import Cut, Demand, ProductionOptions, cut_groups
from jiang_theatre.timing.contracts import TimingOptions


def _turns(count: int) -> str:
    return "\n".join(f"{'甲乙'[i % 2]}：回家。" for i in range(count))


def _plan(text: str, segment_ms: int = 15_000) -> CameraPlan:
    return build_camera_plan(
        text,
        options=CameraOptions(density="dense"),
        timing_options=TimingOptions(segment_ms=segment_ms),
    )


def test_option_defaults_limits_and_immutable_inputs() -> None:
    assert ProductionOptions().model_dump() == {
        "max_ms": 15_000,
        "min_ms": 0,
        "max_shots": 12,
        "max_images": 9,
        "max_audios": 3,
        "preserve_segments": True,
        "require_audio": False,
        "include_layout": True,
    }
    ProductionOptions(max_ms=4_000, min_ms=4_000, max_shots=1, max_images=1, max_audios=0)
    ProductionOptions(max_ms=45_000, min_ms=45_000, max_shots=64, max_images=32, max_audios=16)
    for field, low, high in (
        ("max_ms", 4_000, 45_000),
        ("min_ms", 0, 15_000),
        ("max_shots", 1, 64),
        ("max_images", 1, 32),
        ("max_audios", 0, 16),
    ):
        for invalid in (low - 1, high + 1, True, str(low), float(low)):
            with pytest.raises(ValidationError):
                ProductionOptions.model_validate({field: invalid})
    for flag in ("preserve_segments", "require_audio", "include_layout"):
        for invalid_flag in (0, 1, "true"):
            with pytest.raises(ValidationError):
                ProductionOptions.model_validate({flag: invalid_flag})
    with pytest.raises(ValidationError):
        ProductionOptions(max_ms=4_000, min_ms=4_001)
    with pytest.raises(ValidationError):
        ProductionOptions.model_validate({"max_seconds": 15})
    for obj, name in ((Demand(), "images"), (Cut((1,), ()), "violations")):
        with pytest.raises(FrozenInstanceError):
            setattr(obj, name, ())


def test_reject_missing_or_extra_demands() -> None:
    camera = _plan(_turns(2))
    for n in (1, 3):
        with pytest.raises(ValueError, match="一一对应"):
            cut_groups(camera, (Demand(),) * n, ProductionOptions())


def test_segments_can_be_relaxed_but_not_scenes_or_episodes() -> None:
    camera = _plan(
        "第一集\n内 大厅 日\n"
        + _turns(5)
        + "\n外 门口 夜\n甲：走吧。\n第二集\n内 大厅 日\n甲：你好。",
        segment_ms=4_000,
    )
    before = camera.model_dump_json()
    demands = (Demand(),) * 7
    assert cut_groups(camera, demands, ProductionOptions()) == (
        Cut((1, 2, 3), ()),
        Cut((4, 5), ()),
        Cut((6,), ()),
        Cut((7,), ()),
    )
    relaxed = ProductionOptions(preserve_segments=False)
    assert cut_groups(camera, demands, relaxed) == (
        Cut((1, 2, 3, 4, 5), ()),
        Cut((6,), ()),
        Cut((7,), ()),
    )
    assert camera.model_dump_json() == before


@pytest.mark.parametrize("minimum", [0, 2_000])
def test_rebalance_a_greedy_short_tail(minimum: int) -> None:
    camera = _plan(_turns(6))
    assert camera.shots[3].end_ms <= 4_000 < camera.shots[4].end_ms
    assert camera.total_ms - camera.shots[3].end_ms < 2_000
    options = ProductionOptions(max_ms=4_000, min_ms=minimum)
    assert cut_groups(camera, (Demand(),) * 6, options) == (Cut((1, 2, 3), ()), Cut((4, 5, 6), ()))


def test_keep_a_natural_pause_or_original_seam_when_group_counts_tie() -> None:
    camera = _plan("甲：今天早上我一路从家走到了这里，你怎么就在这个时候才出来？\n乙：还在吗？")
    assert [t.pieces[-1].cut for t in camera.timing.shots] == ["clause", "line_end", "line_end"]
    assert cut_groups(camera, (Demand(),) * 3, ProductionOptions(max_shots=2)) == (
        Cut((1, 2), ()),
        Cut((3,), ()),
    )
    camera = _plan(_turns(5), segment_ms=4_000)
    options = ProductionOptions(preserve_segments=False, max_shots=3)
    assert cut_groups(camera, (Demand(),) * 5, options) == (Cut((1, 2, 3), ()), Cut((4, 5), ()))


def test_caps_include_exact_duration_and_distinct_references_only() -> None:
    camera = _plan(_turns(5))
    opts = ProductionOptions(
        max_ms=camera.total_ms, min_ms=camera.total_ms, max_images=2, max_audios=1
    )
    demand = Demand(("scene", "scene", "face"), ("voice", "voice"))
    assert cut_groups(camera, (demand,) * 5, opts) == (Cut((1, 2, 3, 4, 5), ()),)
    other_image = Demand(("scene", "item"), ("voice",))
    other_audio = Demand(("scene", "item"), ("caller",))
    demands = (demand, demand, other_image, other_image, other_audio)
    for required in (False, True):
        options = ProductionOptions(max_images=2, max_audios=1, require_audio=required)
        assert cut_groups(camera, demands, options) == (
            Cut((1, 2), ()),
            Cut((3, 4), ()),
            Cut((5,), ()),
        )


def test_only_the_head_needs_a_layout_even_if_a_later_shot_would_overflow_alone() -> None:
    camera = _plan(_turns(3))
    plain = Demand(images=("face",))
    layout = Demand(images=("face",), layout=True)
    options = ProductionOptions(max_images=1)
    assert cut_groups(camera, (plain, layout, layout), options) == (Cut((1, 2, 3), ()),)
    assert cut_groups(camera, (layout, plain, layout), options) == (
        Cut((1,), ("too_many_images",)),
        Cut((2, 3), ()),
    )
    off = ProductionOptions(max_images=1, include_layout=False)
    assert cut_groups(camera, (layout,) * 3, off) == (Cut((1, 2, 3), ()),)
    assert cut_groups(camera, (layout,) * 3, ProductionOptions(max_images=2)) == (
        Cut((1, 2, 3), ()),
    )


def test_avoid_a_layout_overflow_even_at_the_cost_of_a_short_group() -> None:
    camera = _plan(_turns(4))
    options = ProductionOptions(max_shots=3, max_images=1, min_ms=1_500)
    layout = Demand(images=("face",), layout=True)
    demands = (Demand(), Demand(), layout, Demand())
    # A 2+2 split would turn the third shot into an invalid group head.
    assert cut_groups(camera, demands, options) == (Cut((1,), ("too_short",)), Cut((2, 3, 4), ()))


@pytest.mark.parametrize("key", ["character:7", "item:3"])
def test_conflicting_versions_never_share_a_group_even_with_a_gap(key: str) -> None:
    camera = _plan(_turns(3))
    old = Demand(versions=((key, "old"), (key, "old")))
    new = Demand(versions=((key, "new"),))
    assert cut_groups(camera, (old, old, new), ProductionOptions()) == (
        Cut((1, 2), ()),
        Cut((3,), ()),
    )
    cuts = cut_groups(camera, (old, Demand(), new), ProductionOptions())
    assert len(cuts) == 2 and not any(c.violations for c in cuts)
    both = Demand(versions=old.versions + new.versions)
    assert cut_groups(camera, (old, both, new), ProductionOptions()) == (
        Cut((1,), ()),
        Cut((2,), ("version_conflict",)),
        Cut((3,), ()),
    )


def test_impossible_shot_keeps_all_diagnostics_and_both_neighbors() -> None:
    camera = _plan("甲：回家。\n乙：" + "风" * 28 + "。\n甲：回家。")
    impossible = Demand(("a", "b"), ("v",), (("prop", "new"), ("prop", "broken")))
    options = ProductionOptions(max_ms=4_000, min_ms=1_000, max_images=1, max_audios=0)
    reasons = ("too_many_images", "too_many_audios", "version_conflict")
    assert cut_groups(camera, (Demand(), impossible, Demand()), options) == (
        Cut((1,), ("too_short",)),
        Cut((2,), ("too_long", *reasons)),
        Cut((3,), ("too_short",)),
    )
    # Neither an image overflow nor a zero audio budget is permission to drop speech.
    camera = _plan(_turns(1))
    for demand, expected in (
        (impossible, reasons),
        (Demand(images=("a", "b")), ("too_many_images",)),
        (Demand(audios=("voice",)), ("too_many_audios",)),
    ):
        assert cut_groups(camera, (demand,), options) == (Cut((1,), ("too_short", *expected)),)


def test_long_input_replays_in_order_without_recursion() -> None:
    camera = _plan(_turns(1_201), segment_ms=45_000)
    options = ProductionOptions(max_ms=45_000, max_shots=17, preserve_segments=False)
    demands = (Demand(),) * len(camera.shots)
    cuts = cut_groups(camera, demands, options)
    assert cuts == cut_groups(camera, demands, options)
    assert all(1 <= len(c.shot_ids) <= 17 and not c.violations for c in cuts)
    assert [k for c in cuts for k in c.shot_ids] == list(range(1, 1_202))
