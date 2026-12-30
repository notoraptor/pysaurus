from collections.abc import Iterable
from typing import Any, Self

from pysaurus.core import functions
from pysaurus.database.saurus.sql_utils import FieldQuery
from pysaurus.database.saurus.video_parser import VideoFieldQueryParser
from pysaurus.dbview.view_tools import SearchDef


def get_jointure(field: str) -> str:
    return "" if "(" in field or "v." in field else "v."


def convert_dict_to_sql(dictionary: dict) -> tuple[str, tuple]:
    keys = list(dictionary.keys())
    where = " AND ".join(f"{get_jointure(key)}{key} = ?" for key in keys)
    parameters = tuple(dictionary[key] for key in keys)
    return where, parameters


def convert_dict_series_to_sql(dicts: Iterable[dict]) -> tuple[str, list]:
    query_pieces = []
    params = []
    for dct in dicts:
        sub_query, sub_params = convert_dict_to_sql(dct)
        query_pieces.append(sub_query)
        params.extend(sub_params)
    query = " OR ".join(f"({sq})" for sq in query_pieces)
    return f"({query})", params


def search_to_sql(search: SearchDef) -> tuple[str, list[str]]:
    assert search.text is not None
    terms = []
    for piece in functions.string_to_pieces(search.text):
        if piece in ("and", "or"):
            piece = f'"{piece}"'
        terms.append(piece)
    if search.cond == "exact":
        # FTS5 pre-filter with adjacency (+), then LIKE on raw data for
        # precision.  Last term gets prefix * so partial-word matches work
        # (e.g. "Some.Val" finds "Some.Value").  LIKE eliminates false
        # positives (e.g. "Some Valentine").
        exact_phrase = search.text.lower()
        terms[-1] = terms[-1] + "*"
        query = (
            "SELECT vt.rowid FROM video_text AS vt "
            "JOIN video AS v ON v.video_id = vt.rowid "
            "LEFT JOIN video_property_text AS pt ON pt.video_id = v.video_id "
            "WHERE vt.video_text MATCH ? "
            "AND LOWER(v.filename || ' ' || v.meta_title || ' ' || COALESCE(pt.property_text, '')) LIKE ?"
        )
        where = [" + ".join(terms), f"%{exact_phrase}%"]
    else:
        terms = [f"{piece}*" for piece in terms]
        if search.cond == "and":
            query = "SELECT rowid FROM video_text WHERE video_text MATCH ?"
            where = [" ".join(terms)]
        else:
            # search.cond == "or"
            query = "SELECT rowid FROM video_text WHERE video_text MATCH ?"
            where = [" OR ".join(terms)]
    return query, where


class GroupCount:
    __slots__ = ("count", "value")

    def __init__(self, value: tuple | None, count: int):
        self.value = value
        self.count = count

    def __str__(self):
        return str((self.value, self.count))

    __repr__ = __str__

    def get_value(self):
        if self.value is None:
            return None
        return self.value[0] if len(self.value) == 1 else self.value

    def get_printable_value(self):
        value = self.get_value()
        return (
            value
            if value is None or isinstance(value, (str, bool, int, float))
            else str(value)
        )

    @classmethod
    def keyof(cls, group_count: Self) -> Any:
        return group_count.get_value()


class ProviderVideoParser(VideoFieldQueryParser):
    def without_thumbnails(self, value) -> FieldQuery:
        return FieldQuery("IIF(LENGTH(vt.thumbnail), 1, 0)", [int(not value)])

    def with_thumbnails(self, value) -> FieldQuery:
        return FieldQuery("IIF(LENGTH(vt.thumbnail), 1, 0)", [int(value)])
