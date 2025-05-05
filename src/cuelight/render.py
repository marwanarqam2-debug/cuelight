"""Human-readable rendering helpers shared by every command."""

from __future__ import annotations

from typing import Any

from cuelight.validation import format_cents


def table(rows: list[dict[str, Any]], columns: list[tuple[str, str]]) -> str:
    """Render rows as an aligned plain-text table.

    ``columns`` is a list of ``(key, header)`` pairs. ``None`` renders as
    ``-`` and booleans as ``yes``/``no``.
    """
    if not rows:
        return "(none)"
    rendered: list[list[str]] = []
    for row in rows:
        line: list[str] = []
        for key, _header in columns:
            value = row.get(key)
            if value is None or value == "":
                line.append("-")
            elif isinstance(value, bool):
                line.append("yes" if value else "no")
            else:
                line.append(str(value))
        rendered.append(line)
    widths = [
        max(len(header), *(len(line[i]) for line in rendered))
        for i, (_key, header) in enumerate(columns)
    ]
    header_line = "  ".join(header.ljust(widths[i]) for i, (_key, header) in enumerate(columns))
    separator = "  ".join("-" * width for width in widths)
    body = ["  ".join(cell.ljust(widths[i]) for i, cell in enumerate(line)) for line in rendered]
    return "\n".join([header_line, separator, *body])


def key_values(data: dict[str, Any], fields: list[tuple[str, str]]) -> str:
    """Render one record as aligned ``label: value`` lines."""
    width = max(len(label) for _key, label in fields)
    lines: list[str] = []
    for key, label in fields:
        value = data.get(key)
        shown = "-" if value is None or value == "" else str(value)
        lines.append(f"{label.ljust(width)} : {shown}")
    return "\n".join(lines)


def money_rows(rows: list[dict[str, Any]], money: dict[str, str]) -> list[dict[str, Any]]:
    """Copies of rows with cent fields rendered for a text table.

    ``money`` maps a source ``*_cents`` key to the display key the
    table column reads; ``None`` renders as ``-``. Shared so command
    modules do not each grow a private copy of this loop.
    """
    rendered = []
    for row in rows:
        item = dict(row)
        for source, target in money.items():
            value = row.get(source)
            item[target] = "-" if value is None else format_cents(int(value))
        rendered.append(item)
    return rendered


def money_field_row(row: dict[str, Any], *keys: str) -> dict[str, Any]:
    """Copy of a row with named cent fields rendered in place.

    ``None`` values stay ``None`` (the table renders them as ``-``).
    Shared so command modules do not each grow a private ``_money``
    copy of this loop.
    """
    shown = dict(row)
    for key in keys:
        if shown.get(key) is not None:
            shown[key] = format_cents(int(shown[key]))
    return shown


def money_suffix_row(row: dict[str, Any], *fields: str) -> dict[str, Any]:
    """Copy of a row with cent fields rendered under suffix-free keys.

    ``amount_cents`` is rendered as ``amount`` alongside the original
    integer, for tables that show both. Shared so command modules do
    not each grow a private ``_money`` copy of this loop.
    """
    shown = dict(row)
    for field in fields:
        shown[field.removesuffix("_cents")] = format_cents(int(row[field]))
    return shown
