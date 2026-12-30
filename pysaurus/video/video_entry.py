from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from pysaurus.video.video_runtime_info import VideoRuntimeInfo


@dataclass(slots=True)
class VideoEntry:
    # table columns: constant data
    filename: str  # vs AbsolutePath
    video_id: int | None = None
    file_size: int = 0
    unreadable: bool = False
    audio_bit_rate: int = 0
    audio_bits: int = 0
    audio_codec: str = ""
    audio_codec_description: str = ""
    bit_depth: int = 0
    channels: int = 0
    container_format: str = ""
    device_name: str = ""
    duration: float = 0.0  # apply abs()
    duration_time_base: int = 0  # or 1
    frame_rate_den: int = 0  # or 1
    frame_rate_num: int = 0
    height: int = 0
    meta_title: str = ""
    rotation: int = 0  # clockwise degrees to apply for display, in [0, 360)
    sample_aspect_ratio_den: int = 1
    sample_aspect_ratio_num: int = 1
    sample_rate: int = 0
    video_codec: str = ""
    video_codec_description: str = ""
    width: int = 0
    # table columns: runtime frozen data
    mtime: float = 0.0
    mtime_utc_offset: int | None = None
    driver_id: str | None = None
    is_file: bool = False
    discarded: float = False
    # related data
    errors: Sequence[str] = field(default_factory=list)
    audio_languages: Sequence[str] = field(default_factory=list)
    subtitle_languages: Sequence[str] = field(default_factory=list)
    # collection data
    date_added: float = 0.0  # set once at insertion: mtime unless given
    date_entry_modified: float | None = None  # as Date(this or mtime if None)
    date_entry_opened: float | None = None  # as Date(this or mtime if None)
    similarity_id: int | None = None
    similarity_id_reencoded: int | None = None

    # Missing: `properties`: dict[str, list[PropUnitType]]
    # Missing: `moves`: list of dicts {video_id => int, filename => str}

    def to_table(
        self, for_update=False, runtime_info: VideoRuntimeInfo | None = None
    ) -> dict[str, Any]:
        output = asdict(self)
        del output["errors"]
        del output["audio_languages"]
        del output["subtitle_languages"]
        del output["date_entry_opened"]
        del output["similarity_id"]
        del output["similarity_id_reencoded"]
        if for_update:
            del output["date_added"]
        else:
            del output["video_id"]
        if runtime_info:
            output["mtime"] = runtime_info.mtime
            output["mtime_utc_offset"] = runtime_info.mtime_utc_offset
            output["driver_id"] = runtime_info.driver_id
            output["is_file"] = runtime_info.is_file
        if not for_update and not output["date_added"]:
            output["date_added"] = output["mtime"]
        return output
