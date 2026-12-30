import enum
import logging
from abc import ABC, abstractmethod
from collections.abc import Collection, Iterable, Sequence
from typing import Any

from pysaurus.application import exceptions
from pysaurus.core.absolute_path import AbsolutePath, PathType
from pysaurus.core.classes import Selector
from pysaurus.core.datestring import Date
from pysaurus.core.notifying import DEFAULT_NOTIFIER
from pysaurus.database.database_algorithms import DatabaseAlgorithms
from pysaurus.database.database_operations import DatabaseOperations
from pysaurus.database.database_settings import DatabaseSettings
from pysaurus.database.db_paths import Basename, DatabasePaths
from pysaurus.database.db_utils import DatabaseSaved, DatabaseToSaveContext
from pysaurus.database.saved_search import SavedSearch
from pysaurus.dbview.view_context import ViewContext
from pysaurus.properties.properties import PropRawType, PropType, PropUnitType
from pysaurus.video.video_entry import VideoEntry
from pysaurus.video.video_pattern import VideoPattern
from pysaurus.video.video_runtime_info import VideoRuntimeInfo
from pysaurus.video.video_search_context import VideoSearchContext

logger = logging.getLogger(__name__)

DB_LOG_PATH = Basename("log_path", "log")
DB_MINIATURES_PATH = Basename("miniatures_path", "miniatures.json")


class Change(enum.StrEnum):
    ADD = enum.auto()
    REMOVE = enum.auto()
    REPLACE = enum.auto()


class AbstractDatabase(ABC):
    """
    Abstract base class for database implementations.

    ARCHITECTURE NOTES (2024):
    ---------------------------
    This class has been refactored to provide a minimal interface:

    - **AbstractDatabase**: Contains ONLY abstract methods (interface) and essential utilities
    - **DatabaseOperations** (database_operations.py): High-level operations (count, get, set, validate)
    - **DatabaseAlgorithms** (database_algorithms.py): Complex algorithms (update, miniatures, moves)

    All high-level operations have been moved to DatabaseOperations and DatabaseAlgorithms.
    Code should now use these classes instead of calling methods directly on AbstractDatabase.
    AbstractDatabase provides two properties to easily use these classes:
    - ops: returns a DatabaseOperations
    - algos: returns a DatabaseAlgorithms

    Benefits:
    - Minimal interface: only ~20 abstract methods to implement
    - Clear separation: interface vs operations vs algorithms
    - Better maintainability: logic is separated from persistence layer
    - Subclass optimizations still work via delegation
    """

    __slots__ = ("app_dir", "in_save_context", "notifier", "ways")
    action = Change

    def __init__(
        self,
        db_folder: PathType,
        notifier=DEFAULT_NOTIFIER,
        *,
        app_dir: AbsolutePath | None = None,
    ):
        db_folder = AbsolutePath.ensure(db_folder).assert_dir()
        self.ways = DatabasePaths(db_folder, (DB_LOG_PATH, DB_MINIATURES_PATH))
        self.notifier = notifier
        self.in_save_context = False
        self.app_dir = app_dir

    def get_database_folder(self) -> AbsolutePath:
        return self.ways.db_folder

    def get_log_path(self) -> AbsolutePath:
        return self.ways.get_path(DB_LOG_PATH)

    def get_miniatures_path(self) -> AbsolutePath:
        return self.ways.get_path(DB_MINIATURES_PATH)

    @abstractmethod
    def get_version(self) -> int:
        """Schema version, stamped on the caches derived from this database."""
        raise NotImplementedError()

    @abstractmethod
    def _set_date(self, date: Date):
        raise NotImplementedError()

    @abstractmethod
    def get_folders(self) -> Iterable[AbsolutePath]:
        raise NotImplementedError()

    @abstractmethod
    def _set_folders(self, folders: list[AbsolutePath]) -> None:
        raise NotImplementedError()

    @abstractmethod
    def get_settings(self) -> DatabaseSettings:
        raise NotImplementedError()

    @abstractmethod
    def _set_settings(self, settings: DatabaseSettings) -> None:
        """Store settings as given; DatabaseOperations.set_settings validates."""
        raise NotImplementedError()

    @abstractmethod
    def get_saved_searches(self) -> list[SavedSearch]:
        """Named ones first, alphabetically, then the others by expression."""
        raise NotImplementedError()

    @abstractmethod
    def _save_search(self, search: SavedSearch) -> None:
        """Insert, or rename a known expression; DatabaseOperations.save_search validates."""
        raise NotImplementedError()

    @abstractmethod
    def _delete_saved_search(self, expression: str) -> None:
        raise NotImplementedError()

    @abstractmethod
    def validate_source_expression(self, expression: str) -> None:
        """Raise InvalidSourceExpression unless the expression compiles."""
        raise NotImplementedError()

    @abstractmethod
    def refresh_discarded(self, folders: list[AbsolutePath] | None = None) -> None:
        """Recompute which videos fall outside the source folders.

        `discarded` is derived from the source folders, not stored by the user,
        so it can drift whenever either side changes -- and until this was
        called from update(), changing the folder list was the only thing that
        recomputed it, which is neither discoverable nor always possible.
        """
        raise NotImplementedError()

    @abstractmethod
    def get_prop_types(
        self, *, name=None, with_type=None, multiple=None, with_enum=None, default=None
    ) -> list[PropType]:
        raise NotImplementedError()

    @abstractmethod
    def prop_type_add(
        self, name: str, prop_type: str | type, definition: PropRawType, multiple: bool
    ) -> None:
        raise NotImplementedError()

    @abstractmethod
    def prop_type_del(self, name):
        raise NotImplementedError()

    @abstractmethod
    def prop_type_set_name(self, old_name, new_name):
        raise NotImplementedError()

    @abstractmethod
    def prop_type_set_multiple(self, name: str, multiple: bool) -> None:
        raise NotImplementedError()

    @abstractmethod
    def get_videos(
        self,
        *,
        include: Sequence[str] | None = None,
        with_moves: bool = False,
        where: dict | None = None,
    ) -> list[VideoPattern]:
        raise NotImplementedError()

    @abstractmethod
    def count_videos(self, *, where: dict | None = None) -> int:
        raise NotImplementedError()

    @abstractmethod
    def has_videos(self, *, where: dict | None = None) -> bool:
        raise NotImplementedError()

    @abstractmethod
    def query_videos(
        self,
        view: ViewContext,
        page_size: int,
        page_number: int,
        selector: Selector | None = None,
    ) -> VideoSearchContext:
        """Query videos with full filtering, grouping, and pagination.

        This is the stateless replacement for VideoProvider.get_current_state().
        All view parameters come from the ViewContext; no internal state is used.
        """
        raise NotImplementedError()

    @abstractmethod
    def get_view_video_ids(
        self, view: ViewContext, selector: Selector | None = None
    ) -> list[int]:
        """Return every video_id matching the given view (and optional selector).

        Lean counterpart to query_videos(): no pagination, no thumbnails, no
        property/language/error hydration. Use this instead of
        query_videos(view, 0, 0) whenever only the id list is needed (batch
        operations on a selection, playlist generation, "select all in view").
        """
        raise NotImplementedError()

    @abstractmethod
    def get_view_position(
        self,
        view: ViewContext,
        field: str,
        value: float,
        selector: Selector | None = None,
    ) -> int | None:
        """Return the 0-based index, in the sorted view, of the video whose
        `field` is nearest to `value`: the first of the equal-nearest run when
        the view is sorted by `field` ascending, the last when descending.
        None if the view is empty. `field` must be the first sorting key of
        the view (ValueError otherwise).
        """
        raise NotImplementedError()

    @abstractmethod
    def videos_get_terms(self) -> dict[int, list[str]]:
        raise NotImplementedError()

    @abstractmethod
    def videos_get_moves(self) -> Iterable[tuple[int, list[dict]]]:
        """
        Return an iterable of potential moves.
        Each potential move is represented by a couple:
        - The video ID of the (not found) vido which may have been moved.
        - A list of dictionaries, each describing
          a potential destination (found) video. Required fields:
          - "video_id" : video ID of destination video.
          - "filename": standard path of destination video.
        """
        raise NotImplementedError()

    @abstractmethod
    def video_entry_del(self, video_id: int) -> None:
        raise NotImplementedError()

    @abstractmethod
    def video_entry_set_filename(
        self, video_id: int, path: AbsolutePath
    ) -> AbsolutePath:
        """Map video to new path in database.

        Return the previous path related to video.
        """
        raise NotImplementedError()

    @abstractmethod
    def videos_set_field(self, field: str, changes: dict[int, Any]):
        raise NotImplementedError()

    @abstractmethod
    def videos_add(
        self,
        video_entries: list[VideoEntry],
        runtime_info: dict[AbsolutePath, VideoRuntimeInfo],
    ) -> None:
        raise NotImplementedError()

    @abstractmethod
    def _thumbnails_add(self, filename_to_thumb_name: dict[str, str]) -> None:
        raise NotImplementedError()

    @abstractmethod
    def videos_tag_get(
        self, name: str, indices: Sequence[int] = ()
    ) -> dict[int, list[PropUnitType]]:
        """
        Return all values for given property
        :param name: name of property
        :param indices: indices of video to get property values.
            Default is all videos.
        :return: a dictionary mapping a video ID to the list
            of property values associated to this video for this
            property in the database.
        """
        raise NotImplementedError()

    @abstractmethod
    def video_entry_set_tags(
        self, video_id: int, properties: dict, merge=False
    ) -> None:
        """Set many properties for a single video."""
        raise NotImplementedError()

    @abstractmethod
    def videos_tag_set(
        self,
        name: str,
        updates: dict[int | None, Collection[PropUnitType]],
        action: Change = Change.REPLACE,
    ):
        """
        Set one property for many videos.

        :param name: property name
        :param updates: dict mapping a video ID to property values
            If there is only 1 key which is None in the dict,
            then all video indices will be updated.
        :param action: update policy (for each video ID):
            - "replace" (default): replace old values with new values
            - "add": add new values to existing values
            - "remove": remove given values from existing values
        """
        raise NotImplementedError()

    def _notify_fields_modified(self, fields: Sequence[str], *, is_property=False):
        """Save database after fields were modified."""
        self.save()

    def to_save(self):
        """Return a save context.

        Save context forbids any save while in context,
        and make a save as long as we exit the context.

        This is useful if a piece of code may generate many save calls
        while we just want one final save at the end.
        """
        return DatabaseToSaveContext(self)

    def save(self):
        """Save database.

        Do not save if we're in a save context returned by `to_save`.
        Otherwise, save using private method _save().
        """
        # Do not save if in save context
        if self.in_save_context:
            logger.info("Saving deactivated in context.")
            return
        # We can save. Save database.
        self._save()
        # Notify database is saved.
        self.notifier.notify(DatabaseSaved(self))

    def _save(self):
        """Actually saves database.

        Do nothing by default, as database may have automatic save.
        If your database must be manually saved, consider overriding this method.
        """

    def __close__(self):
        """Close database."""
        logger.info(f"Database closed: {self.get_name()}")

    def reopen(self):
        pass

    def get_name(self) -> str:
        """Get database name."""
        return self.get_database_folder().title

    def rename(self, new_name: str) -> None:
        if new_name.startswith("."):
            raise exceptions.PysaurusError(
                f"Database name must not start with dot: {new_name}"
            )
        self.ways = self.ways.renamed(new_name)

    @property
    def ops(self) -> DatabaseOperations:
        return DatabaseOperations(self)

    @property
    def algos(self) -> DatabaseAlgorithms:
        return DatabaseAlgorithms(self)
