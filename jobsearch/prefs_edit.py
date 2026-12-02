"""Changing one preference in `jobsearch.toml` without disturbing the rest.

Python's standard library reads TOML but can't write it, and rewriting the
whole file would drop the user's comments. So this edits just the line that
holds the key, and checks the result with the normal loader before saving.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

from jobsearch import prefs
from jobsearch.files import write_atomic

_HEADER = re.compile(r"^\s*\[([A-Za-z0-9_.-]+)\]\s*(#.*)?$")
_KEY = re.compile(r"^\s*([A-Za-z0-9_-]+)\s*=")


def to_toml(value: Any) -> str:
    """A TOML literal for a boolean, integer or string, or a list of them."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        # TOML basic strings use the same escapes JSON does for these characters.
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ", ".join(to_toml(item) for item in value) + "]"
    raise prefs.PrefsError([f"can't write a {type(value).__name__} to jobsearch.toml"])


def _value_end(lines: list[str], start: int) -> int:
    """The index after the last line of the value whose key is on `start`.

    Reads the value as TOML does, so a `#` or bracket inside a string doesn't
    count, and an array or a multi-line string can span lines.
    """
    text = "".join(lines[start:])
    i = text.index("=") + 1
    depth = 0
    while i < len(text):
        char = text[i]
        if char in "\"'":
            quote = char * 3 if text.startswith(char * 3, i) else char
            i += len(quote)
            while i < len(text) and not text.startswith(quote, i):
                # Only basic strings have escapes, such as \" inside "...".
                i += 2 if char == '"' and text[i] == "\\" else 1
            i += len(quote)
        elif char == "#":
            newline = text.find("\n", i)
            i = len(text) if newline == -1 else newline
        elif char == "\n" and depth <= 0:
            break
        else:
            depth += (char in "[{") - (char in "]}")
            i += 1
    return start + text.count("\n", 0, i) + 1


def set_value(text: str, dotted: str, value: Any) -> str:
    """Return `text` with `dotted` (such as "search.pay_floor") set to `value`."""
    section, _, key = dotted.rpartition(".")
    lines = text.splitlines(keepends=True)
    current = ""
    section_seen = section == ""
    insert_at = None
    for index, line in enumerate(lines):
        header = _HEADER.match(line)
        if header:
            if current == section:
                break  # the key wasn't in its section; insert before the next one
            current = header.group(1)
            if current == section:
                section_seen = True
                insert_at = index + 1
            continue
        if current != section:
            continue
        match = _KEY.match(line)
        if match:
            insert_at = index + 1
            if match.group(1) == key:
                end = _value_end(lines, index)
                indent = line[: len(line) - len(line.lstrip())]
                lines[index:end] = [f"{indent}{key} = {to_toml(value)}\n"]
                return "".join(lines)
    new_line = f"{key} = {to_toml(value)}\n"
    if not section_seen:
        tail = "" if not lines or lines[-1].endswith("\n") else "\n"
        return "".join(lines) + f"{tail}\n[{section}]\n{new_line}"
    if section == "" and insert_at is None:
        insert_at = 0
    lines.insert(insert_at if insert_at is not None else len(lines), new_line)
    return "".join(lines)


def _leaves(data: dict[str, Any], prefix: tuple[str, ...] = ()) -> dict[tuple[str, ...], Any]:
    """Every value in a parsed TOML document, keyed by its path of table names."""
    found: dict[tuple[str, ...], Any] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            found |= _leaves(value, (*prefix, key))
        else:
            found[(*prefix, key)] = value
    return found


def update(path: Path, dotted: str, value: Any) -> prefs.Prefs:
    """Set one preference, refusing any change that leaves the file invalid."""
    old = path.read_text(encoding="utf-8")
    new = set_value(old, dotted, value)
    try:
        before_data = tomllib.loads(old)
    except tomllib.TOMLDecodeError as error:
        raise prefs.PrefsError([f"jobsearch.toml doesn't parse: {error}"]) from None
    try:
        after_data = tomllib.loads(new)
    except tomllib.TOMLDecodeError as error:
        raise prefs.PrefsError([f"the change would break jobsearch.toml: {error}"]) from None
    before, after = _leaves(before_data), _leaves(after_data)
    changed = {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)}
    changed.discard(tuple(dotted.split(".")))
    if changed:
        others = ", ".join(sorted(".".join(key) for key in changed))
        raise prefs.PrefsError([f"setting {dotted} would also change {others}"])
    loaded = prefs.from_dict(after_data)
    # A misspelled section is reported as the section, such as "locaton".
    if any(dotted == unknown or dotted.startswith(unknown + ".") for unknown in loaded.warnings):
        raise prefs.PrefsError([f"{dotted} isn't a preference"])
    write_atomic(path, new)
    return loaded


def current(prefs_obj: prefs.Prefs, dotted: str) -> Any:
    data: Any = prefs.to_dict(prefs_obj)
    for part in dotted.split("."):
        if not isinstance(data, dict) or part not in data:
            raise prefs.PrefsError([f"{dotted} isn't a preference"])
        data = data[part]
    return data
