"""Deterministic segmentation, shot design, continuity, and timecode generation."""

from __future__ import annotations

from dataclasses import dataclass

from jiang_theatre.lighting import design_lighting
from jiang_theatre.models import (
    ENGINE_VERSION,
    EngineOptions,
    EpisodeTiming,
    ParseResult,
    Scene,
    Segment,
    Shot,
    SourceLine,
    Storyboard,
)
from jiang_theatre.pacing import (
    Bucket,
    Piece,
    build_buckets,
    fit_episode,
    pace_for,
    pieces_for_scene,
    round_tenth,
    stable_int,
)

_DIALOGUE_SIZES = ("中景", "近景", "近景", "特写")
_ACTION_SIZES = ("远景", "全景", "中景", "近景", "细节")
_MOVEMENTS = ("固定", "缓慢推近", "横移", "跟随", "手持", "缓慢拉远")


@dataclass(frozen=True)
class _ShotContent:
    pieces: tuple[Piece, ...]
    duration: float
    subject: str
    shot_size: str
    movement: str


def _unique_lines(pieces: tuple[Piece, ...]) -> tuple[SourceLine, ...]:
    return tuple({piece.line.line_id: piece.line for piece in pieces}.values())


def _shot_count(bucket: Bucket, fit: float, shot_seconds: float) -> int:
    duration = bucket.seconds(fit)
    desired = max(1, round(duration / shot_seconds))
    return min(12, len(bucket.pieces), desired)


def _partition(pieces: tuple[Piece, ...], count: int) -> tuple[tuple[Piece, ...], ...]:
    total = len(pieces)
    return tuple(
        pieces[(index * total) // count : ((index + 1) * total) // count] for index in range(count)
    )


def _allocate_durations(
    groups: tuple[tuple[Piece, ...], ...], fit: float, total: float
) -> tuple[float, ...]:
    weights = [sum(piece.seconds(fit) for piece in group) for group in groups]
    weight_sum = sum(weights)
    durations: list[float] = []
    for weight in weights[:-1]:
        durations.append(max(0.1, round_tenth(total * weight / weight_sum)))
    durations.append(round_tenth(total - sum(durations)))
    if durations[-1] < 0.1:
        deficit = 0.1 - durations[-1]
        durations[-1] = 0.1
        durations[0] = round_tenth(durations[0] - deficit)
    return tuple(durations)


def _subject_of(pieces: tuple[Piece, ...], presence: tuple[str, ...]) -> str:
    for piece in reversed(pieces):
        if piece.line.kind == "dialogue" and piece.line.speaker:
            return piece.line.speaker
    text = " ".join(piece.text for piece in pieces)
    for name in presence:
        if name in text:
            return name
    return ""


def _description(scene: Scene, content: _ShotContent) -> str:
    framing = content.subject if content.subject else "场景空镜或物件细节"
    parts = [
        f"{scene.location}，{scene.time_of_day}，{content.shot_size}，{content.movement}，画面主体：{framing}。"
    ]
    for piece in content.pieces:
        line = piece.line
        text = piece.text if len(piece.text) <= 240 else piece.text[:237] + "..."
        if line.kind == "action":
            parts.append(f"动作：{text}")
            continue
        speaker = line.speaker or "说话人未标注"
        emotion = f"（{line.emotion}）" if line.emotion else ""
        if line.speaker is None:
            voice = "对白"
        else:
            voice = (
                "画外音，只有声音"
                if line.voice == "vo" or speaker != content.subject
                else "同期对白"
            )
        parts.append(f"{speaker}{emotion}，{voice}：{text}")
    description = "\n".join(parts)
    return description if len(description) <= 2000 else description[:1997] + "..."


def _contents_for_bucket(
    bucket: Bucket,
    scene: Scene,
    fit: float,
    segment_id: int,
    options: EngineOptions,
    previous_subject: str,
) -> tuple[tuple[_ShotContent, ...], str]:
    pace = pace_for(options)
    count = _shot_count(bucket, fit, pace.shot_seconds)
    groups = _partition(bucket.pieces, count)
    segment_duration = max(5.0, round_tenth(bucket.seconds(fit)))
    durations = _allocate_durations(groups, fit, segment_duration)
    presence = tuple(
        dict.fromkeys([*scene.cast, *(line.speaker or "" for line in _unique_lines(bucket.pieces))])
    )
    presence = tuple(name for name in presence if name)
    contents: list[_ShotContent] = []
    for index, (group, duration) in enumerate(zip(groups, durations, strict=True), start=1):
        subject = _subject_of(group, presence)
        dialogue = any(piece.line.kind == "dialogue" for piece in group)
        sizes = _DIALOGUE_SIZES if dialogue else _ACTION_SIZES
        size = sizes[stable_int(options.seed, segment_id, index, "size") % len(sizes)]
        movement = _MOVEMENTS[stable_int(options.seed, segment_id, index, "move") % len(_MOVEMENTS)]
        if subject and subject == previous_subject:
            alternatives = [name for name in presence if name != subject]
            if alternatives:
                subject = alternatives[
                    stable_int(options.seed, segment_id, index, "reverse") % len(alternatives)
                ]
            else:
                subject = ""
                size = "细节"
        content = _ShotContent(group, duration, subject, size, movement)
        contents.append(content)
        previous_subject = subject
    return tuple(contents), previous_subject


def generate_storyboard(parse: ParseResult, options: EngineOptions | None = None) -> Storyboard:
    """Generate a fully deterministic storyboard; no timestamp is embedded."""

    options = options or EngineOptions()
    segments: list[Segment] = []
    timings: list[EpisodeTiming] = []
    warnings = list(parse.warnings)
    global_time = 0.0
    previous_subject = ""

    episode_numbers = [episode.number for episode in parse.episodes]
    for scene in parse.scenes:
        if scene.episode not in episode_numbers:
            episode_numbers.append(scene.episode)

    for episode in episode_numbers:
        scenes = tuple(scene for scene in parse.scenes if scene.episode == episode)
        plan = fit_episode(scenes, options)
        episode_start = global_time
        for scene in scenes:
            pieces = pieces_for_scene(scene, options)
            for bucket in build_buckets(pieces, options, plan.fit):
                segment_id = len(segments) + 1
                contents, previous_subject = _contents_for_bucket(
                    bucket, scene, plan.fit, segment_id, options, previous_subject
                )
                duration = round_tenth(sum(content.duration for content in contents))
                shots: list[Shot] = []
                shot_start = global_time
                for index, content in enumerate(contents, start=1):
                    shot_end = round_tenth(shot_start + content.duration)
                    shots.append(
                        Shot(
                            shot_id=sum(len(segment.shots) for segment in segments)
                            + len(shots)
                            + 1,
                            segment_id=segment_id,
                            index=index,
                            start=shot_start,
                            end=shot_end,
                            duration=content.duration,
                            shot_size=content.shot_size,  # type: ignore[arg-type]
                            movement=content.movement,  # type: ignore[arg-type]
                            subject=content.subject,
                            line_ids=tuple(
                                dict.fromkeys(piece.line.line_id for piece in content.pieces)
                            ),
                            description=_description(scene, content),
                        )
                    )
                    shot_start = shot_end
                segment_end = round_tenth(global_time + duration)
                segments.append(
                    Segment(
                        segment_id=segment_id,
                        episode=episode,
                        scene=scene.number,
                        start=global_time,
                        end=segment_end,
                        duration=duration,
                        line_ids=tuple(
                            dict.fromkeys(piece.line.line_id for piece in bucket.pieces)
                        ),
                        presence=tuple(dict.fromkeys(name for name in scene.cast if name)),
                        shots=tuple(shots),
                        lighting=design_lighting(_unique_lines(bucket.pieces), scene),
                    )
                )
                global_time = segment_end
        effective = round_tenth(global_time - episode_start)
        feasible = effective <= options.episode_target_seconds + 0.11
        if not feasible:
            warnings.append(f"第{episode}集在可播语速下限内仍超过目标时长，未强行截断台词")
        timings.append(
            EpisodeTiming(
                episode=episode,
                target_seconds=options.episode_target_seconds,
                natural_seconds=round_tenth(plan.natural_seconds),
                effective_seconds=effective,
                fit=plan.fit,
                compressed=plan.fit < 0.9999,
                feasible=feasible,
            )
        )

    return Storyboard(
        engine_version=ENGINE_VERSION,
        source_sha256=parse.source_sha256,
        options=options,
        segments=tuple(segments),
        episode_timings=tuple(timings),
        total_seconds=global_time,
        total_shots=sum(len(segment.shots) for segment in segments),
        warnings=tuple(dict.fromkeys(warnings)),
    )
