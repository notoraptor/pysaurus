import logging
from collections.abc import Collection, Iterable, Sequence
from typing import Any, cast

from searchexp.errors import ExpressionError

from pysaurus.application import exceptions
from pysaurus.core import notifications
from pysaurus.core.absolute_path import AbsolutePath
from pysaurus.core.classes import Selector
from pysaurus.core.datestring import Date
from pysaurus.core.functions import string_to_pieces
from pysaurus.core.notifying import DEFAULT_NOTIFIER
from pysaurus.core.path_tree import PathTree
from pysaurus.database.abstract_database import AbstractDatabase, Change
from pysaurus.database.database_settings import DatabaseSettings
from pysaurus.database.db_paths import Basename
from pysaurus.database.saurus.prop_type_search import prop_type_search
from pysaurus.database.saurus.pysaurus_connection import PysaurusConnection
from pysaurus.database.saurus.saurus_database_algorithms import SaurusDatabaseAlgorithms
from pysaurus.database.saurus.sql_useful_constants import WRITABLE_FIELDS
from pysaurus.database.saurus.sql_utils import sql_placeholders
from pysaurus.database.saurus.video_mega_group import (
    _compile_source_expression,
    video_mega_group,
    video_mega_ids,
    video_mega_position,
)
from pysaurus.database.saurus.video_mega_search import (
    video_mega_count,
    video_mega_exists,
    video_mega_search,
    video_mega_source_count,
)
from pysaurus.database.saurus.video_mega_utils import _chunk_ids, _get_video_moves
from pysaurus.database.saved_search import SavedSearch
from pysaurus.dbview.field_stat import FieldStat
from pysaurus.dbview.view_context import ViewContext
from pysaurus.properties.properties import PropRawType, PropType, PropUnitType
from pysaurus.video.video_entry import VideoEntry
from pysaurus.video.video_pattern import VideoPattern
from pysaurus.video.video_runtime_info import VideoRuntimeInfo

logger = logging.getLogger(__name__)

DB_SQL_PATH = Basename("sql_path", "full.db")


class PysaurusCollection(AbstractDatabase):
    __slots__ = ("db",)

    @property
    def algos(self) -> SaurusDatabaseAlgorithms:
        return SaurusDatabaseAlgorithms(self)

    def get_version(self) -> int:
        return self.db.get_version()

    def __init__(
        self,
        path,
        folders=None,
        notifier=DEFAULT_NOTIFIER,
        *,
        app_dir: AbsolutePath | None = None,
    ):
        super().__init__(path, notifier, app_dir=app_dir)
        self.ways.add_path(DB_SQL_PATH)
        self._open_db()
        if folders:
            self.ops.set_folders(
                set(self.get_folders())
                | {AbsolutePath.ensure(folder) for folder in folders}
            )

    def rename(self, new_name: str) -> None:
        super().rename(new_name)
        self._open_db()

    def _open_db(self) -> None:
        self.db = PysaurusConnection(self.ways.get_path(DB_SQL_PATH).path)
        self.db.modify(
            "UPDATE collection SET name = ? WHERE collection_id = 0", [self.get_name()]
        )

    def query_videos(
        self,
        view: ViewContext,
        page_size: int,
        page_number: int,
        selector: Selector | None = None,
    ):
        grouped_by_moves = view.grouping and view.grouping.field == "move_id"
        output = video_mega_group(
            self.db,
            sources=view.sources,
            source_expression=view.source_expression,
            grouping=view.grouping,
            classifier=view.classifier,
            group=view.group,
            search=view.search,
            sorting=view.sorting,
            selector=selector,
            page_size=page_size,
            page_number=page_number,
            with_moves=grouped_by_moves,
        )
        # Compute classifier stats from result groups
        output.classifier_stats = [
            FieldStat(value=group.get_value(), count=group.count, is_property=False)
            for group in output.result_groups
        ]
        # Compute source count
        output.source_count = video_mega_source_count(self.db, sources=view.sources)
        return output

    def get_view_video_ids(
        self, view: ViewContext, selector: Selector | None = None
    ) -> list[int]:
        return video_mega_ids(
            self.db,
            sources=view.sources,
            source_expression=view.source_expression,
            grouping=view.grouping,
            classifier=view.classifier,
            group=view.group,
            search=view.search,
            selector=selector,
        )

    def get_view_position(
        self,
        view: ViewContext,
        field: str,
        value: float,
        selector: Selector | None = None,
    ) -> int | None:
        return video_mega_position(
            self.db,
            sources=view.sources,
            source_expression=view.source_expression,
            grouping=view.grouping,
            classifier=view.classifier,
            group=view.group,
            search=view.search,
            sorting=view.sorting,
            selector=selector,
            field=field,
            value=value,
        )

    def _set_date(self, date: Date):
        self.db.modify("UPDATE collection SET date_updated = ?", [date.time])

    def get_folders(self) -> Iterable[AbsolutePath]:
        with self.db:
            return [
                AbsolutePath(row["source"])
                for row in self.db.query("SELECT source FROM collection_source")
            ]

    def refresh_discarded(self, folders: list[AbsolutePath] | None = None) -> None:
        folders_tree = PathTree(self.get_folders() if folders is None else folders)
        videos = self.db.query_all("SELECT video_id, filename FROM video")
        self.db.modify_many(
            "UPDATE video SET discarded = ? WHERE video_id = ?",
            [
                (
                    not folders_tree.in_folders(AbsolutePath(video["filename"])),
                    video["video_id"],
                )
                for video in videos
            ],
        )

    def _set_folders(self, folders: list[AbsolutePath]) -> None:
        self.refresh_discarded(folders)
        self.db.modify_many(
            "INSERT OR IGNORE INTO collection_source (source) VALUES (?)",
            [(path.path,) for path in folders],
        )

    def get_settings(self) -> DatabaseSettings:
        row = self.db.query_one(
            "SELECT p.name AS generalize_title_property, "
            "c.copy_overwrites_unique_properties "
            "FROM collection AS c "
            "LEFT JOIN property AS p ON p.property_id = c.generalize_title_property_id "
            "WHERE c.collection_id = 0"
        )
        return DatabaseSettings(
            generalize_title_property=row["generalize_title_property"],
            copy_overwrites_unique_properties=bool(
                row["copy_overwrites_unique_properties"]
            ),
        )

    def _set_settings(self, settings: DatabaseSettings) -> None:
        property_id = None
        if settings.generalize_title_property is not None:
            row = self.db.query_one(
                "SELECT property_id FROM property WHERE name = ?",
                [settings.generalize_title_property],
            )
            if row is None:
                raise exceptions.PropertyNotFound(settings.generalize_title_property)
            property_id = row["property_id"]
        self.db.modify(
            "UPDATE collection SET generalize_title_property_id = ?, "
            "copy_overwrites_unique_properties = ? WHERE collection_id = 0",
            [property_id, int(settings.copy_overwrites_unique_properties)],
        )

    def get_saved_searches(self) -> list[SavedSearch]:
        return [
            SavedSearch(expression=row["expression"], name=row["name"])
            for row in self.db.query_all(
                "SELECT expression, name FROM saved_search "
                "ORDER BY name IS NULL, name COLLATE NOCASE, expression"
            )
        ]

    def _save_search(self, search: SavedSearch) -> None:
        self.db.modify(
            "INSERT INTO saved_search (expression, name) VALUES (?, ?) "
            "ON CONFLICT (expression) DO UPDATE SET name = excluded.name",
            [search.expression, search.name],
        )

    def _delete_saved_search(self, expression: str) -> None:
        self.db.modify("DELETE FROM saved_search WHERE expression = ?", [expression])

    def validate_source_expression(self, expression: str) -> None:
        try:
            _compile_source_expression(self.db, expression)
        except ExpressionError as exc:
            raise exceptions.InvalidSourceExpression(exc.format_message()) from exc

    def videos_tag_get(
        self, name: str, indices: Sequence[int] = ()
    ) -> dict[int, list[PropUnitType]]:
        (pt,) = self.get_prop_types(name=name)
        output = {}
        # Chunked even when unrestricted (chunks defaults to a single empty
        # chunk): a selection can have more ids than SQLite allows as bound
        # variables in one query (SQLITE_LIMIT_VARIABLE_NUMBER).
        chunks = list(_chunk_ids(list(indices))) if indices else [()]
        with self.db:
            for chunk in chunks:
                for row in self.db.query(
                    "SELECT pv.video_id, pv.property_value "
                    "FROM video_property_value AS pv "
                    "JOIN property AS p "
                    "ON pv.property_id = p.property_id "
                    "WHERE p.name = ?"
                    + (
                        f" AND pv.video_id IN ({sql_placeholders(len(chunk))})"
                        if chunk
                        else ""
                    ),
                    [name] + list(chunk),
                ):
                    output.setdefault(row[0], []).append(pt.from_string(row[1]))
        return output

    def videos_tag_set(
        self,
        name: str,
        updates: dict[int | None, Collection[PropUnitType]],
        action: Change = Change.REPLACE,
    ):
        if not updates:
            return

        (pt,) = self.get_prop_types(name=name)
        video_ids = list(updates.keys())
        update_all_videos = len(video_ids) == 1 and video_ids[0] is None
        if not update_all_videos and not all(
            isinstance(video_id, int) for video_id in video_ids
        ):
            raise TypeError("All video_ids must be integers")
        for video_id in video_ids:
            updates[video_id] = pt.instantiate(updates[video_id])

        property_id = pt.property_id

        if update_all_videos:
            values = updates[None]
            # Update all video
            if action == Change.REMOVE:
                self.db.modify_many(
                    "DELETE FROM video_property_value "
                    "WHERE property_id = ? "
                    "AND property_value = ?",
                    [(property_id, value) for value in values],
                )
            else:
                all_video_ids = [
                    row["video_id"]
                    for row in self.db.query_all("SELECT video_id FROM video")
                ]
                if action == Change.REPLACE:
                    self.db.modify(
                        "DELETE FROM video_property_value WHERE property_id = ?",
                        [property_id],
                    )
                self.db.modify_many(
                    "INSERT OR IGNORE INTO video_property_value "
                    "(video_id, property_id, property_value) VALUES (?, ?, ?)",
                    (
                        (video_id, property_id, value)
                        for video_id in all_video_ids
                        for value in values
                    ),
                )
        else:
            # Update only video indices present in `updates`
            if action == Change.REMOVE:
                self.db.modify_many(
                    "DELETE FROM video_property_value "
                    "WHERE video_id = ? "
                    "AND property_id = ? "
                    "AND property_value = ? ",
                    [
                        (video_id, property_id, value)
                        for video_id, values in updates.items()
                        for value in values
                    ],
                )
            else:
                if action == Change.REPLACE:
                    # Chunked: `updates` can cover more video ids than SQLite
                    # allows as bound variables in one query. Cast: this
                    # branch is only reached when `not update_all_videos`,
                    # already validated above to be all int.
                    for chunk in _chunk_ids(cast(list[int], video_ids)):
                        self.db.modify(
                            f"DELETE FROM video_property_value "
                            f"WHERE property_id = ? "
                            f"AND video_id IN ({sql_placeholders(len(chunk))})",
                            [property_id] + list(chunk),
                        )
                self.db.modify_many(
                    "INSERT OR IGNORE INTO video_property_value "
                    "(video_id, property_id, property_value) VALUES (?, ?, ?)",
                    (
                        (video_id, property_id, value)
                        for video_id, values in updates.items()
                        for value in values
                    ),
                )

        # 3. Update FTS5 properties column if property is string type
        if pt.type == "str":
            self._update_fts_properties(None if update_all_videos else video_ids)

    def video_entry_set_tags(
        self, video_id: int, properties: dict, merge=False
    ) -> None:
        if not properties:
            return
        props: dict[str, PropType] = {pt.name: pt for pt in self.get_prop_types()}
        validated_properties = {
            name: props[name].to_str(props[name].instantiate(values))
            for name, values in properties.items()
        }
        string_properties = [name for name in properties if props[name].type == "str"]
        unique_prop_indices = [
            props[name].property_id for name in properties if not props[name].multiple
        ]
        if not merge:
            self.db.modify(
                f"DELETE FROM video_property_value WHERE video_id = ? "
                f"AND property_id IN ({sql_placeholders(len(properties))})",
                [video_id] + [props[name].property_id for name in properties],
            )
        elif unique_prop_indices:
            self.db.modify(
                f"DELETE FROM video_property_value WHERE video_id = ? "
                f"AND property_id IN ({sql_placeholders(len(unique_prop_indices))})",
                [video_id] + unique_prop_indices,
            )
        self.db.modify_many(
            "INSERT OR IGNORE INTO video_property_value "
            "(video_id, property_id, property_value) VALUES (?, ?, ?)",
            (
                (video_id, props[name].property_id, value)
                for name, values in validated_properties.items()
                for value in values
            ),
        )
        if string_properties:
            self._update_fts_properties([video_id])
        self._notify_fields_modified(list(properties.keys()), is_property=True)

    def get_prop_types(
        self, *, name=None, with_type=None, multiple=None, with_enum=None, default=None
    ) -> list[PropType]:
        return prop_type_search(
            self.db,
            name=name,
            with_type=with_type,
            multiple=multiple,
            with_enum=with_enum,
            default=default,
        )

    def prop_type_add(
        self, name: str, prop_type: str | type, definition: PropRawType, multiple: bool
    ) -> None:
        prop_def = PropType.define(name, prop_type, definition, multiple)
        if self.get_prop_types(name=prop_def.name):
            raise exceptions.PropertyAlreadyExists(prop_def.name)
        property_id = self.db.modify(
            "INSERT INTO property (name, type, multiple) VALUES (?, ?, ?)",
            [prop_def.name, prop_def.type, int(prop_def.multiple)],
        )
        enum_values = prop_def.enumeration or prop_def.default
        self.db.modify_many(
            "INSERT INTO property_enumeration (property_id, enum_value, rank) "
            "VALUES (?, ?, ?)",
            [(property_id, value, rank) for rank, value in enumerate(enum_values)],
        )

    def prop_type_del(self, name: str):
        video_ids = []
        pt = self.db.query_one(
            "SELECT property_id, type FROM property WHERE name = ?", [name]
        )
        if pt is None:
            raise ValueError(f"Property not found: {name}")
        if pt["type"] == "str":
            with self.db:
                video_ids = [
                    row[0]
                    for row in self.db.query(
                        "SELECT DISTINCT video_id FROM video_property_value "
                        "WHERE property_id = ?",
                        [pt["property_id"]],
                    )
                ]

        self.db.modify("DELETE FROM property WHERE name = ?", [name])

        if video_ids:
            self._update_fts_properties(video_ids)
        self._notify_fields_modified([name], is_property=True)

    def prop_type_set_name(self, old_name, new_name):
        if self.get_prop_types(name=old_name):
            if self.get_prop_types(name=new_name):
                raise exceptions.PropertyAlreadyExists(new_name)
            self.db.modify(
                "UPDATE property SET name = ? WHERE name = ?", [new_name, old_name]
            )

    def prop_type_set_multiple(self, name: str, multiple: bool) -> None:
        props = self.get_prop_types(name=name)
        if props:
            (pt,) = props
            if multiple and pt.type == "bool":
                # Guarded here too: this path bypasses PropType.define.
                raise exceptions.BooleanPropertyCannotBeMultiple(name)
            if bool(pt.multiple) is bool(multiple):
                raise exceptions.PropertyAlreadyMultiple(name, multiple)
            if not multiple:
                res = self.db.query_one(
                    "SELECT COUNT(p.property_value) AS nb, v.filename AS filename "
                    "FROM video_property_value AS p "
                    "JOIN video AS v ON p.video_id = v.video_id "
                    "WHERE p.property_id = ? "
                    "GROUP BY p.video_id ORDER BY nb DESC LIMIT 1",
                    [pt.property_id],
                )
                if res["nb"] > 1:
                    raise exceptions.PropertyToUniqueError(name, res["filename"])
            self.db.modify(
                "UPDATE property SET multiple = ? WHERE name = ?",
                [int(bool(multiple)), name],
            )

    def get_videos(
        self,
        *,
        include: Sequence[str] | None = None,
        with_moves: bool = False,
        where: dict | None = None,
    ) -> list[VideoPattern]:
        return video_mega_search(
            self.db, include=include, with_moves=with_moves, where=where
        )

    def count_videos(self, *, where: dict | None = None) -> int:
        return video_mega_count(self.db, where=where)

    def has_videos(self, *, where: dict | None = None) -> bool:
        return video_mega_exists(self.db, where=where)

    def videos_get_terms(self) -> dict[int, list[str]]:
        output = {}
        for row in self.db.query_all(
            """
                SELECT v.video_id,
                v.filename || ' ' || v.meta_title || ' ' || COALESCE(pv.property_text, '')
                FROM video AS v
                LEFT JOIN video_property_text AS pv ON v.video_id = pv.video_id
                """
        ):
            t_all_str = string_to_pieces(row[1])
            t_all_str_low = string_to_pieces(row[1].lower())
            output[row[0]] = (
                t_all_str if t_all_str == t_all_str_low else (t_all_str + t_all_str_low)
            )
        return output

    def videos_get_moves(self) -> Iterable[tuple[int, list[dict]]]:
        return _get_video_moves(self.db)

    def video_entry_set_filename(
        self, video_id: int, path: AbsolutePath
    ) -> AbsolutePath:
        path = AbsolutePath.ensure(path)
        if not path.isfile():
            raise FileNotFoundError(f"File not found: {path}")
        (video,) = self.get_videos(
            include=["filename"], where={"video_id": video_id, "unreadable": False}
        )
        old_filename = AbsolutePath.ensure(video.filename)
        if old_filename == path:
            raise ValueError(f"New path is the same as old path: {path}")

        self.db.modify(
            "UPDATE video SET filename = ? WHERE video_id = ?", [path.path, video_id]
        )

        self._notify_fields_modified(
            (
                "title",
                "title_numeric",
                "file_title",
                "file_title_numeric",
                "filename_numeric",
                "disk",
                "filename",
            )
        )

        return old_filename

    def video_entry_del(self, video_id: int) -> None:
        self.db.modify("DELETE FROM video WHERE video_id = ?", [video_id])
        self._notify_fields_modified(["move_id"])

    def videos_set_field(self, field: str, changes: dict[int, Any]):
        self.db.modify_many(
            f"UPDATE video SET {WRITABLE_FIELDS[field]} = ? WHERE video_id = ?",
            ((value, video_id) for video_id, value in changes.items()),
        )

    def videos_add(
        self,
        video_entries: list[VideoEntry],
        runtime_info: dict[AbsolutePath, VideoRuntimeInfo],
    ) -> None:
        self._map_filenames_to_video_ids(video_entries)
        old_entries = [entry for entry in video_entries if entry.video_id is not None]
        new_entries = [entry for entry in video_entries if entry.video_id is None]
        self._update_video_entries(old_entries, runtime_info)
        self._add_pure_new_entries(new_entries, runtime_info)
        unreadable = {
            entry.filename: entry.errors for entry in video_entries if entry.unreadable
        }
        if unreadable:
            self.notifier.notify(notifications.VideoInfoErrors(unreadable))

    def _update_video_entries(
        self,
        entries: list[VideoEntry],
        runtime_info: dict[AbsolutePath, VideoRuntimeInfo],
    ):
        if not entries:
            return
        dicts = [
            entry.to_table(True, runtime_info[AbsolutePath(entry.filename)])
            for entry in entries
        ]
        fields = list(dicts[0].keys())
        self.db.modify_many(
            f"UPDATE video "
            f"SET {','.join(f'{field} = :{field}' for field in fields)} "
            f"WHERE video_id = :video_id",
            dicts,
        )

        to_add_errors = []
        to_add_languages = []
        for entry in entries:
            to_add_errors.extend((entry.video_id, error) for error in entry.errors)
            to_add_languages.extend(
                (entry.video_id, "a", code, rank)
                for rank, code in enumerate(entry.audio_languages)
            )
            to_add_languages.extend(
                (entry.video_id, "s", code, rank)
                for rank, code in enumerate(entry.subtitle_languages)
            )

        # Consolidate DELETEs with IN clause for better performance
        video_ids = [entry.video_id for entry in entries]
        if video_ids:
            placeholders = sql_placeholders(len(video_ids))
            self.db.modify(
                f"DELETE FROM video_error WHERE video_id IN ({placeholders})", video_ids
            )
            self.db.modify(
                f"DELETE FROM video_language WHERE video_id IN ({placeholders})",
                video_ids,
            )
        self.db.modify_many(
            "INSERT INTO video_error (video_id, error) VALUES (?, ?)", to_add_errors
        )
        self.db.modify_many(
            "INSERT INTO video_language (video_id, stream, lang_code, rank) "
            "VALUES (?, ?, ?, ?)",
            to_add_languages,
        )

    def _add_pure_new_entries(
        self,
        entries: list[VideoEntry],
        runtime_info: dict[AbsolutePath, VideoRuntimeInfo],
    ):
        if not entries:
            return
        dicts = [
            entry.to_table(False, runtime_info[AbsolutePath(entry.filename)])
            for entry in entries
        ]
        fields = list(dicts[0].keys())
        self.db.modify_many(
            f"INSERT INTO video ({','.join(fields)}) "
            f"VALUES ({','.join(f':{field}' for field in fields)})",
            dicts,
        )
        self._map_filenames_to_video_ids(entries, strict=True)
        errors = [
            (entry.video_id, error) for entry in entries for error in entry.errors
        ]
        audio_languages = [
            (entry.video_id, "a", code, rank)
            for entry in entries
            for rank, code in enumerate(entry.audio_languages)
        ]
        subtitle_languages = [
            (entry.video_id, "s", code, rank)
            for entry in entries
            for rank, code in enumerate(entry.subtitle_languages)
        ]
        self.db.modify_many(
            "INSERT INTO video_error (video_id, error) VALUES (?, ?)", errors
        )
        self.db.modify_many(
            "INSERT INTO video_language (video_id, stream, lang_code, rank) "
            "VALUES (?, ?, ?, ?)",
            audio_languages + subtitle_languages,
        )

    def _map_filenames_to_video_ids(
        self, entries: list[VideoEntry], *, strict: bool = False
    ) -> dict[str, VideoEntry]:
        db = self.db
        entry_map = {entry.filename: entry for entry in entries}
        if len(entry_map) != len(entries):
            raise ValueError("Duplicate filenames in entries")
        filenames = list(entry_map.keys())
        nb_matched = 0
        with db:
            for row in db.query(
                f"SELECT filename, video_id FROM video "
                f"WHERE filename IN ({sql_placeholders(len(filenames))})",
                filenames,
            ):
                entry_map[row[0]].video_id = row[1]
                nb_matched += 1
        if strict and nb_matched != len(entries):
            raise RuntimeError(f"Expected {len(entries)} video IDs, got {nb_matched}")
        return entry_map

    def _update_fts_properties(self, video_ids=None):
        """Update the `properties` column in FTS5 video_text table.

        Rebuilds properties from video_property_text view.
        Filename and meta_title are handled by triggers.

        For small sets, uses modify_many with per-row subquery.
        For large sets (>half the table), falls back to full table UPDATE...FROM
        which is faster due to single-pass optimization.
        Avoids WHERE rowid IN(...) which is extremely slow on FTS5.
        """
        if video_ids is not None:
            total = self.db.query_one("SELECT COUNT(*) FROM video_text")[0]
            if len(video_ids) > total // 2:
                video_ids = None
        if video_ids is None:
            self.db.modify(
                "UPDATE video_text SET properties = ("
                "SELECT pysaurus_text_to_fts(property_text) "
                "FROM video_property_text WHERE video_id = video_text.rowid"
                ")"
            )
        else:
            self.db.modify_many(
                "UPDATE video_text SET properties = ("
                "SELECT pysaurus_text_to_fts(property_text) "
                "FROM video_property_text WHERE video_id = ?"
                ") WHERE rowid = ?",
                [(vid, vid) for vid in video_ids],
            )

    def repair_fts(self):
        """Rebuild FTS5 video_text table and triggers from scratch."""
        # Drop all triggers and table
        self.db.modify("DROP TRIGGER IF EXISTS on_video_insert")
        self.db.modify("DROP TRIGGER IF EXISTS on_video_update_filename")
        self.db.modify("DROP TRIGGER IF EXISTS on_video_update_meta_title")
        self.db.modify("DROP TRIGGER IF EXISTS on_video_delete")
        self.db.modify("DROP TABLE IF EXISTS video_text")
        # Recreate table and triggers
        self.db.modify(
            "CREATE VIRTUAL TABLE video_text "
            "USING fts5(filename, meta_title, properties)"
        )
        self.db.modify(
            "CREATE TRIGGER on_video_insert AFTER INSERT ON video BEGIN "
            "INSERT INTO video_text (rowid, filename, meta_title) "
            "VALUES (NEW.video_id, pysaurus_text_to_fts(NEW.filename), "
            "pysaurus_text_to_fts(NEW.meta_title)); END"
        )
        self.db.modify(
            "CREATE TRIGGER on_video_update_filename "
            "AFTER UPDATE OF filename ON video BEGIN "
            "UPDATE video_text SET filename = pysaurus_text_to_fts(NEW.filename) "
            "WHERE rowid = OLD.video_id; END"
        )
        self.db.modify(
            "CREATE TRIGGER on_video_update_meta_title "
            "AFTER UPDATE OF meta_title ON video BEGIN "
            "UPDATE video_text SET meta_title = pysaurus_text_to_fts(NEW.meta_title) "
            "WHERE rowid = OLD.video_id; END"
        )
        self.db.modify(
            "CREATE TRIGGER on_video_delete DELETE ON video BEGIN "
            "DELETE FROM video_text WHERE rowid = OLD.video_id; END"
        )
        # Populate FTS from video data
        self.db.modify(
            "INSERT INTO video_text (rowid, filename, meta_title, properties) "
            "SELECT v.video_id, pysaurus_text_to_fts(v.filename), "
            "pysaurus_text_to_fts(v.meta_title), pysaurus_text_to_fts(t.property_text) "
            "FROM video AS v LEFT JOIN video_property_text AS t "
            "ON v.video_id = t.video_id"
        )

    def _thumbnails_add(self, filename_to_thumb_name: dict[str, str]) -> None:
        with self.db:
            filename_to_video_id = {
                row[0]: row[1]
                for row in self.db.query(
                    f"SELECT filename, video_id FROM video "
                    f"WHERE filename IN ({sql_placeholders(len(filename_to_thumb_name))})",
                    list(filename_to_thumb_name.keys()),
                )
            }
        if len(filename_to_video_id) != len(filename_to_thumb_name):
            raise RuntimeError(
                f"Expected {len(filename_to_thumb_name)} videos, "
                f"found {len(filename_to_video_id)}"
            )
        self.db.modify_many(
            "INSERT OR REPLACE INTO video_thumbnail (video_id, thumbnail) VALUES (?, ?)",
            (
                (
                    filename_to_video_id[filename],
                    AbsolutePath(thumb_path).read_binary_file(),
                )
                for filename, thumb_path in filename_to_thumb_name.items()
            ),
        )
