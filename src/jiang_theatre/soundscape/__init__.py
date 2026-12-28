"""4D. Auditable dialogue and sound direction without synthesis."""

from jiang_theatre.soundscape.contracts import (
    DeliveryNote,
    SoundEdit,
    SoundFrame,
    SoundIssue,
    SoundOptions,
    SoundTrack,
    VoiceMark,
    VoiceWindow,
)
from jiang_theatre.soundscape.evidence import SoundCue, extract_sound_cues
from jiang_theatre.soundscape.plan import SoundPlan, build_sound_plan
from jiang_theatre.soundscape.report import (
    sound_diff_markdown,
    sound_group_payload,
    sound_markdown,
    sound_trace,
)
from jiang_theatre.soundscape.rhythm import Pause, Stress

__all__ = [
    "SoundCue",
    "VoiceMark",
    "VoiceWindow",
    "SoundOptions",
    "SoundEdit",
    "SoundFrame",
    "SoundIssue",
    "SoundTrack",
    "DeliveryNote",
    "Pause",
    "Stress",
    "SoundPlan",
    "build_sound_plan",
    "sound_diff_markdown",
    "sound_group_payload",
    "sound_markdown",
    "sound_trace",
    "extract_sound_cues",
]
