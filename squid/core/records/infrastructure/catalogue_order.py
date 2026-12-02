"""Catalogue order for published and indexed record identities."""

from sqlalchemy import String, func
from sqlalchemy.sql.elements import ColumnElement, SQLColumnExpression


def door_opening(category: ColumnElement[str]) -> ColumnElement[str]:
    """A door category key's opening size, such as `3x3` or `3x3x2`; null for other kinds."""
    return func.substring(category, r"^door:door\|([0-9]+x[0-9]+(?:x[0-9]+)?)\|")


def category_order_key(category: ColumnElement[str]) -> ColumnElement[str]:
    """Order by restriction count and numeric opening dimensions, with extenders ordered by length.

    Fixed-width decimal components keep the key usable by the public list's string cursors.
    Category keys contain canonical restriction IDs once each, regardless of their aliases.
    """
    restrictions = func.substring(category, r":r\[([0-9,]*)\]:p\[")
    count = func.cardinality(func.string_to_array(restrictions, ","))
    opening = door_opening(category)
    length = func.substring(category, r"^extender:extender\|[^|]*\|([0-9]+)\|")
    width = func.coalesce(func.split_part(opening, "x", 1), length)
    height = func.split_part(opening, "x", 2)
    depth = func.coalesce(func.nullif(func.split_part(opening, "x", 3), ""), "1")
    return func.concat(
        *(
            func.lpad(func.coalesce(component.cast(String), "9999999999"), 10, "0")
            for component in (count, width, height, depth)
        ),
        type_=String,
    )


def category_series(category: SQLColumnExpression[str]) -> ColumnElement[str]:
    """A category key without its door opening or extender length.

    Categories sharing it form a series: the same pattern and restrictions at every size.
    """
    door = func.regexp_replace(category, r"^door:door\|[^|]*\|", "door:door|")
    return func.regexp_replace(door, r"^(extender:extender\|[^|]*)\|[^|]*\|", r"\1|", type_=String)
