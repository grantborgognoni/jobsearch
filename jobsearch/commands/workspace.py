"""Commands for the workspace itself: creating it, checking it and its preferences."""

from __future__ import annotations

import argparse
import json
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from jobsearch import db, doctor, managed, prefs, prefs_edit
from jobsearch.commands.common import CommandError, emit
from jobsearch.workspace import Workspace
from jobsearch.workspace import find as find_workspace

LEVEL_MARK = {"ok": "ok  ", "warn": "warn", "fail": "FAIL"}


def initialize(root: Path) -> list[str]:
    """Create or update a workspace. Safe to run again; returns what changed."""
    ws = Workspace(root.resolve())
    changes = managed.plan(ws)
    managed.apply(changes)
    done = [f"{c.action}d {c.path.relative_to(ws.root)}" for c in changes]
    # Not `open_tracker`, which would migrate before this could report it.
    with closing(db.connect(ws.db_path)) as conn:
        applied = db.migrate(conn, ws.backups_dir)
    done += [f"applied migration {name}" for name in applied]
    return done


def cmd_init(args: argparse.Namespace) -> int:
    root = Path(args.path)
    if not root.is_dir():
        raise CommandError(f"{root} isn't a folder")
    done = initialize(root)
    text = "\n".join(f"  {line}" for line in done) or "  already up to date"
    result = {"workspace": str(root.resolve()), "changes": done}
    emit(result, args.json, f"Workspace ready:\n{text}")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    ws = find_workspace()
    is_public = None if args.offline else doctor.github_is_public
    checks = doctor.run_checks(ws, is_public=is_public)
    fixed: list[str] = []
    if args.fix and any(c.fixable for c in checks):
        fixed = initialize(ws.root)
        checks = doctor.run_checks(ws, is_public=is_public)
    failed = any(c.level == "fail" for c in checks)
    lines = [f"[fixed] {change}" for change in fixed]
    for c in checks:
        hint = "  (fix with `jobsearch doctor --fix`)" if c.fixable else ""
        lines.append(f"[{LEVEL_MARK[c.level]}] {c.name}: {c.message}{hint}")
    data = {"ok": not failed, "checks": [asdict(c) for c in checks], "fixed": fixed}
    emit(data, args.json, "\n".join(lines))
    return 1 if failed else 0


def cmd_prefs(args: argparse.Namespace) -> int:
    ws = find_workspace()
    data = prefs.to_dict(prefs.load(ws.prefs_path))
    lines = []
    for section, values in data.items():
        if isinstance(values, dict):
            lines += [f"{section}.{k} = {v!r}" for k, v in values.items()]
        else:
            lines.append(f"{section} = {values!r}")
    emit(data, args.json, "\n".join(lines))
    return 0


def _parse_value(raw: str):
    """Values are JSON, so lists and strings are unambiguous; a bare word is a string."""
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def cmd_prefs_set(args: argparse.Namespace) -> int:
    ws = find_workspace()
    value = _parse_value(args.value)
    loaded = prefs.load(ws.prefs_path)
    if args.add or args.remove:
        existing = prefs_edit.current(loaded, args.key)
        if not isinstance(existing, list):
            raise CommandError(f"{args.key} isn't a list, so --add and --remove don't apply")
        items = value if isinstance(value, list) else [value]
        if args.add:
            value = existing + [i for i in items if i not in existing]
        else:
            value = [i for i in existing if i not in items]
    prefs_edit.update(ws.prefs_path, args.key, value)
    emit({"key": args.key, "value": value}, args.json, f"{args.key} = {json.dumps(value)}")
    return 0


def register(command) -> None:
    p = command("init", cmd_init, "Create or update a workspace in a folder")
    p.add_argument("path", nargs="?", default=".", help="the folder (default: here)")

    p = command("doctor", cmd_doctor, "Check the workspace and report problems")
    p.add_argument("--fix", action="store_true", help="repair what can be repaired")
    p.add_argument("--offline", action="store_true", help="skip checks that use the network")

    command("prefs", cmd_prefs, "Show your preferences, with defaults filled in")

    p = command("prefs-set", cmd_prefs_set, "Change one preference in jobsearch.toml")
    p.add_argument("key", help="such as search.pay_floor or location.metros")
    p.add_argument("value", help='a JSON value, such as 180000, "NY" or ["A", "B"]')
    group = p.add_mutually_exclusive_group()
    group.add_argument("--add", action="store_true", help="add the value(s) to a list")
    group.add_argument("--remove", action="store_true", help="remove the value(s) from a list")
