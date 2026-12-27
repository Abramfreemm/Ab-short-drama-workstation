"""Time-faithful plotting adapter for one non-empty scene."""

from __future__ import annotations

from jiang_theatre.grading.plan import GradePlan


def grade_svg(plan: GradePlan, scene: int) -> str:
    from jiang_theatre.grading.chart import ChartSample, render_chart

    selected = plan.scene(scene)
    if not selected.frame_ids:
        raise ValueError("空场没有可绘制的情绪曲线")
    samples = []
    for fid in selected.frame_ids:
        f = plan.frame(fid)
        samples.append(
            ChartSample(
                frame_id=f.frame_id,
                shot_id=f.shot_id,
                group_id=f.group_id,
                start_ms=f.start_ms,
                end_ms=f.end_ms,
                tension=f.end.tension,
                pressure=f.end.pressure,
                intimacy=f.end.intimacy,
                peak=f.peak,
                accent=f.accent is not None,
                manual=f.manual,
                dark=any(q.mode != "lit" for q in (f.opening, *f.steps)),
            )
        )
    header = plan.lighting.track.scenes[scene - 1].header
    return render_chart(
        tuple(samples), scene=scene, title=f"{header} · 导演版 V{plan.lighting.book.revision}"
    )
