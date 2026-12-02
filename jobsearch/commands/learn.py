"""`jobsearch learn ...`: record Claude's answers to the questions `find` asks.

Each answer is a fact, checked against the tables before it's saved to
`learned.toml`, or a decision about one role recorded in the tracker. Run
`jobsearch find --rejudge` afterward to apply the answers to the roles the
search held back.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict
from functools import partial

from jobsearch import db, filters, learned, location, pay, prefs, tracker
from jobsearch import find as finder
from jobsearch.commands.common import CommandError, add_command, emit, open_tracker
from jobsearch.workspace import find as find_workspace

# Notes on skipped roles say which entry matched loosely, so rejections can be
# counted per entry across searches.
TITLE_NOTE = "title check: {entry}"
# Rejections under one entry, with none kept, before suggesting it match only as a phrase.
PHRASE_ONLY_AFTER = 5


def cmd_place(args: argparse.Namespace) -> int:
    ws = find_workspace()
    if not args.not_a_place and not args.metro:
        raise CommandError("give --metro (a metro area, or none), or --not-a-place")
    loaded = prefs.load(ws.prefs_path)
    fact = learned.check_place(
        args.name,
        given=args.given or "",
        countries=args.country,
        region=args.region or "",
        metro=args.metro or "",
        not_a_place=args.not_a_place,
        own_metros=loaded.location.metros,
    )
    learned.save(ws.root, learned.with_place(learned.load(ws.root), fact))
    if fact.not_a_place:
        text = f"Learned: {fact.name!r} isn't a place."
    else:
        where = fact.region or ", ".join(location.country_name(c) for c in fact.countries)
        metro = f", part of {fact.metro}" if fact.metro else ", in no metro"
        text = f"Learned: {fact.name} is in {where}{metro}."
    emit(asdict(fact), args.json, text)
    return 0


def cmd_remote(args: argparse.Namespace) -> int:
    ws = find_workspace()
    fact = learned.check_remote(args.company, args.country, args.anywhere)
    learned.save(ws.root, learned.with_remote(learned.load(ws.root), fact))
    where = "anywhere" if fact.anywhere else ", ".join(fact.countries)
    emit(asdict(fact), args.json, f"Learned: {fact.company} hires remotely in {where}.")
    return 0


def cmd_pay(args: argparse.Namespace) -> int:
    ws = find_workspace()
    if (args.yearly is None) == (not args.none):
        raise CommandError("give --yearly <amount>, or --none when no base pay is stated")
    if args.yearly is not None and args.yearly <= 0:
        raise CommandError("--yearly must be above 0")
    loaded = prefs.load(ws.prefs_path)
    currency = loaded.search.currency.upper()
    with open_tracker(ws) as conn:
        rows = tracker.role_postings(conn, args.role)
    if not rows:
        raise CommandError(f"no role {args.role} with a posting")
    figures = [
        learned.PayFigure(row["url"], row["company"], row["title"], args.yearly, currency)
        for row in rows
    ]
    learned.save(ws.root, learned.with_pay(learned.load(ws.root), figures))
    floor = loaded.search.pay_floor
    if args.yearly is None:
        verdict = "kept" if loaded.search.keep_unlisted_pay or not floor else "dropped"
        text = f"Role {args.role}: no base pay stated, so it's {verdict}."
    else:
        verdict = "kept" if args.yearly >= floor else "dropped"
        text = f"Role {args.role}: {pay.money(args.yearly, currency)}/yr, so it's {verdict}"
        text += f" (floor {pay.money(floor, currency)})." if floor else "."
    result = {"role_id": args.role, "yearly": args.yearly, "currency": currency, "verdict": verdict}
    emit(result, args.json, text)
    return 0


def cmd_titles(args: argparse.Namespace) -> int:
    ws = find_workspace()
    if not (args.keep or args.skip):
        raise CommandError("give --keep and --skip with the role IDs you judged")
    both = set(args.keep) & set(args.skip)
    if both:
        raise CommandError(f"role {min(both)} is both kept and skipped")
    loaded = prefs.load(ws.prefs_path)
    held = finder.held_titles(ws.root)
    unknown = (set(args.keep) | set(args.skip)) - set(held)
    if unknown:
        raise CommandError(f"role {min(unknown)} isn't held back by the last search")

    def entry(role: int) -> str:
        tier, matched = filters.title_match(held[role]["job"]["title"], loaded.search.titles)
        return matched if tier == filters.CHECK and matched else "?"

    tally: dict[str, dict[str, int]] = {}
    for role in args.keep:
        tally.setdefault(entry(role), {"kept": 0, "skipped": 0})["kept"] += 1
    clock = tracker.Clock()
    with open_tracker(ws) as conn:
        with db.transaction(conn):
            for role in args.skip:
                name = entry(role)
                note = TITLE_NOTE.format(entry=name)
                tracker.track(conn, role, clock, status="skipped", note=note)
                tally.setdefault(name, {"kept": 0, "skipped": 0})["skipped"] += 1
        if args.keep:
            finder.accept_titles(ws.root, args.keep)
        for name, counts in tally.items():
            counts["skipped_ever"] = tracker.skipped_with_note(conn, TITLE_NOTE.format(entry=name))
    suggest = [
        name
        for name, c in tally.items()
        if name != "?" and c["kept"] == 0 and c["skipped_ever"] >= PHRASE_ONLY_AFTER
    ]
    lines = [f"Kept {len(args.keep)} and skipped {len(args.skip)} loosely matching titles."]
    for name in suggest:
        lines.append(
            f'"{name}" has matched {tally[name]["skipped_ever"]} titles loosely that you passed '
            f'on. Writing it as "={name}" in search.titles makes it match only as a phrase.'
        )
    result = {"kept": args.keep, "skipped": args.skip, "by_entry": tally, "phrase_only": suggest}
    emit(result, args.json, "\n".join(lines))
    return 0


def register(command) -> None:
    parent = command(
        "learn", None, "Record answers to the questions a search asks", json_flag=False
    )
    sub = parent.add_subparsers(dest="learn_command", metavar="<command>", required=True)
    add = partial(add_command, sub)

    p = add("place", cmd_place, "Record where a place the tables don't know is")
    p.add_argument("name", help="the name as the search reported it, such as bastrop")
    p.add_argument(
        "--given",
        help="the state or country the search reported with it, such as region:TX or country:DE",
    )
    p.add_argument(
        "--country", action="append", default=[], help="its country code (repeat for an area)"
    )
    p.add_argument("--region", help="its state or province")
    p.add_argument("--metro", help="the metro area it's part of, or none")
    p.add_argument("--not-a-place", action="store_true", help="the words don't name a place")

    p = add("remote", cmd_remote, "Record where a company hires for remote roles that don't say")
    p.add_argument("company")
    p.add_argument("--country", action="append", default=[], help="a country code (repeat)")
    p.add_argument("--anywhere", action="store_true", help="any country")

    p = add("pay", cmd_pay, "Record a role's yearly base pay, read from its posting")
    p.add_argument("role", type=int)
    p.add_argument("--yearly", type=int, help="yearly base pay in your currency")
    p.add_argument("--none", action="store_true", help="the posting states no base pay")

    p = add("titles", cmd_titles, "Keep or skip roles whose titles matched loosely")
    p.add_argument("--keep", type=int, nargs="+", default=[], metavar="ROLE")
    p.add_argument("--skip", type=int, nargs="+", default=[], metavar="ROLE")
