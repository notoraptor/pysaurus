import sqlite3
from collections.abc import Iterable

from pysaurus.core.absolute_path import AbsolutePath
from pysaurus.core.classes import StringedTuple
from pysaurus.core.datestring import Date
from pysaurus.properties.properties import PropUnitType
from pysaurus.video.video_pattern import MoveType, VideoPattern


class F:
    audio_bit_rate = 0
    audio_bits = 1
    audio_codec = 2
    audio_codec_description = 3
    bit_depth = 4
    channels = 5
    container_format = 6
    date_entry_modified = 7
    date_entry_opened = 8
    device_name = 9
    discarded = 10
    driver_id = 11
    duration = 12
    duration_time_base = 13
    file_size = 14
    filename = 15
    frame_rate_den = 16
    frame_rate_num = 17
    height = 18
    is_file = 19
    meta_title = 20
    mtime = 21
    sample_rate = 22
    similarity_id = 23
    similarity_id_reencoded = 24
    unreadable = 25
    video_codec = 26
    video_codec_description = 27
    video_id = 28
    width = 29
    watched = 30
    rotation = 31
    sample_aspect_ratio_den = 32
    sample_aspect_ratio_num = 33
    date_added = 34
    mtime_utc_offset = 35
    # Special fields, not from "video" table
    thumbnail = 36
    with_thumbnails = 37


def get_video_table_fields() -> Iterable[str]:
    return sorted(
        (
            field
            for field in dir(F)
            if "a" <= field[0] <= "z" and getattr(F, field) < F.thumbnail
        ),
        key=lambda field: getattr(F, field),
    )


VIDEO_TABLE_FIELD_NAMES = get_video_table_fields()

FORMATTED_VIDEO_TABLE_FIELDS = ", ".join(
    f"v.{field} AS {field}" for field in VIDEO_TABLE_FIELD_NAMES
)


class SQLVideoWrapper(VideoPattern):
    __slots__ = (
        "_audio_languages",
        "_errors",
        "_moves",
        "_properties",
        "_subtitle_languages",
        "data",
    )

    def __init__(
        self,
        data: sqlite3.Row,
        audio_languages=(),
        subtitle_languages=(),
        errors=(),
        json_properties: dict | None = None,
        moves=(),
    ):
        # Data must contains key "with_thumbnails"
        self.data = data
        self._audio_languages = audio_languages or []
        self._subtitle_languages = subtitle_languages or []
        self._errors = errors or []
        self._properties = json_properties or {}
        self._moves = moves or []  # list of dicts {video_id => int, filename => str}

    @property
    def filename(self) -> AbsolutePath:
        return AbsolutePath(self.data[F.filename])

    @property
    def video_id(self):
        return self.data[F.video_id]

    @property
    def file_size(self):
        return self.data[F.file_size]

    @property
    def unreadable(self) -> bool:
        return bool(self.data[F.unreadable])

    @property
    def audio_bit_rate(self):
        return self.data[F.audio_bit_rate]

    @property
    def audio_bits(self):
        return self.data[F.audio_bits]

    @property
    def audio_codec(self):
        return self.data[F.audio_codec]

    @property
    def audio_codec_description(self):
        return self.data[F.audio_codec_description]

    @property
    def bit_depth(self):
        return self.data[F.bit_depth]

    @property
    def channels(self):
        return self.data[F.channels]

    @property
    def container_format(self):
        return self.data[F.container_format]

    @property
    def device_name(self):
        return self.data[F.device_name]

    @property
    def duration(self) -> int | float:
        value: float = abs(self.data[F.duration])
        return (
            value
            if isinstance(value, int)
            else (int(value) if value.is_integer() else value)
        )

    @property
    def duration_time_base(self):
        return self.data[F.duration_time_base] or 1

    @property
    def frame_rate_den(self):
        return self.data[F.frame_rate_den] or 1

    @property
    def frame_rate_num(self):
        return self.data[F.frame_rate_num]

    @property
    def height(self):
        return self.data[F.height]

    @property
    def meta_title(self):
        return self.data[F.meta_title]

    @property
    def sample_rate(self):
        return self.data[F.sample_rate]

    @property
    def video_codec(self):
        return self.data[F.video_codec]

    @property
    def video_codec_description(self):
        return self.data[F.video_codec_description]

    @property
    def width(self):
        return self.data[F.width]

    @property
    def rotation(self):
        return self.data[F.rotation]

    @property
    def sample_aspect_ratio_num(self):
        return self.data[F.sample_aspect_ratio_num]

    @property
    def sample_aspect_ratio_den(self):
        return self.data[F.sample_aspect_ratio_den] or 1

    @property
    def errors(self) -> list[str]:
        return self._errors

    @property
    def audio_languages(self) -> list[str]:
        return self._audio_languages

    @property
    def subtitle_languages(self) -> list[str]:
        return self._subtitle_languages

    @property
    def properties(self) -> dict[str, list[PropUnitType]]:
        return self._properties

    @property
    def moves(self) -> list[MoveType]:
        return self._moves

    @property
    def thumbnail(self) -> bytes:
        return self.data[F.thumbnail]

    @property
    def mtime(self):
        return self.data[F.mtime]

    @property
    def mtime_utc_offset(self) -> int | None:
        return self.data[F.mtime_utc_offset]

    @property
    def driver_id(self):
        return self.data[F.driver_id]

    @property
    def discarded(self) -> bool:
        return bool(self.data[F.discarded])

    @property
    def date_entry_modified(self) -> Date:
        value = self.data[F.date_entry_modified]
        return Date(value if value is not None else self.mtime)

    @property
    def date_entry_opened(self) -> Date:
        value = self.data[F.date_entry_opened]
        return Date(value if value is not None else self.mtime)

    @property
    def similarity_id(self):
        return self.data[F.similarity_id]

    @property
    def similarity_id_reencoded(self):
        return self.data[F.similarity_id_reencoded]

    @property
    def date_added(self) -> float:
        return self.data[F.date_added]

    @property
    def watched(self) -> bool:
        return bool(self.data[F.watched])

    # derived

    @property
    def found(self) -> bool:
        return bool(self.data[F.is_file])

    @property
    def with_thumbnails(self) -> bool:
        return bool(self.data[F.with_thumbnails])

    @property
    def move_id(self) -> StringedTuple | None:
        return StringedTuple((self.size, self.length)) if self._moves else None

    @errors.setter
    def errors(self, errors):
        self._errors = errors

    @audio_languages.setter
    def audio_languages(self, audio_languages):
        self._audio_languages = audio_languages

    @subtitle_languages.setter
    def subtitle_languages(self, subtitle_languages):
        self._subtitle_languages = subtitle_languages

    @properties.setter
    def properties(self, properties):
        self._properties = properties

    @moves.setter
    def moves(self, moves):
        self._moves = moves
