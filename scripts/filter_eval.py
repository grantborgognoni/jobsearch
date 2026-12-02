#!/usr/bin/env python3
"""Measure the filters against real postings, to find what the rules miss.

Unit tests show the rules do what we meant. This shows where what we meant
differs from the real world: titles dropped that a person would want, places
judged wrongly, pay misread, and different roles merged as duplicates.

    filter_eval.py collect --seed jobsearch/data/seed_companies.csv
    filter_eval.py sample [--exclude .eval2 ...]
    (independent agents or people write .eval/labels/*.jsonl, see LABELS below)
    filter_eval.py score [--variants variants.json]

Titles are scored by tier: phrase matches, loose matches that Claude checks,
and the rest. Pay is scored by the decisions a floor makes, since a misread
figure only costs something when it drops a role without asking.

Everything is written under .eval/, which is gitignored: it holds real
postings. Only the title, location and pay strings are kept, never the
posting text, so no names of real people end up in the corpus.

This needs the network and isn't run in CI.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import random
import sys
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jobsearch import filters, location, model, pay, prefs  # noqa: E402
from jobsearch.boards import ADAPTERS  # noqa: E402
from jobsearch.boards.base import Job  # noqa: E402
from jobsearch.http import HttpClient  # noqa: E402

# JOBSEARCH_EVAL_DIR points a checkout, such as a git worktree, at a shared corpus.
EVAL = Path(os.environ.get("JOBSEARCH_EVAL_DIR", ROOT / ".eval"))

# Search profiles the title labels are judged against. Varied on purpose, so
# the rules aren't only checked against the kind of role the author wanted.
TITLE_PROFILES = {
    "software": ["Software Engineer"],
    "data-science": ["Data Scientist"],
    "ml": ["Machine Learning Engineer"],
    "sre": ["Site Reliability Engineer"],
    "eng-manager": ["Engineering Manager"],
    "product-manager": ["Product Manager"],
    "designer": ["Product Designer"],
    "sales": ["Account Executive"],
}
TITLE_PROFILE_TEXT = {
    "software": "a software engineer who builds products and services (any stack)",
    "data-science": "a data scientist (analysis, statistics, experimentation, modeling)",
    "ml": "a machine learning engineer (training, serving and shipping ML systems)",
    "sre": "a site reliability or infrastructure engineer focused on reliability and operations",
    "eng-manager": "an engineering manager who manages a team of engineers",
    "product-manager": "a product manager",
    "designer": "a product (UX/UI) designer",
    "sales": "an account executive who sells (closing deals, quota-carrying)",
}

# Location profiles, written as preferences and as plain language for labelers.
LOCATION_PROFILES = {
    "nyc-or-remote-us": (
        {
            "country": "US",
            "home_region": "NY",
            "home_metro": "New York",
            "metros": ["New York"],
            "remote": "country",
        },
        "Lives in New York City. Will work on-site or hybrid in the New York metro area, "
        "or fully remote for any employer that hires in the United States.",
    ),
    "austin-only-onsite": (
        {
            "country": "US",
            "home_region": "TX",
            "home_metro": "Austin",
            "metros": ["Austin"],
            "remote": "none",
        },
        "Lives in Austin, Texas. Wants on-site or hybrid roles in the Austin area only. "
        "No remote roles.",
    ),
    "remote-us-only": (
        {"country": "US", "home_region": "OH", "remote": "country"},
        "Lives in Ohio, won't relocate or commute to an office. Wants fully remote roles "
        "open to people living anywhere in the United States, or in Ohio specifically.",
    ),
    "remote-canada": (
        {"country": "CA", "home_region": "ON", "remote": "country"},
        "Lives in Ontario, Canada. Wants fully remote roles open to people in Canada.",
    ),
}

LABELS = """
Label files, one JSON object per line, in .eval/labels/:

titles.jsonl     {"id": ..., "fits": ["software", ...], "unsure": [...]}
locations.jsonl  {"id": ..., "keep": {"nyc-or-remote-us": true, ...}}  null means unsure
pay.jsonl        {"id": ..., "ranges": [{"min": 150000, "max": 180000, "currency": "USD",
                  "period": "year", "ote": false}], "base_yearly_max": 180000 or null}
merges.jsonl     {"id": ..., "same_role": true}
"""


# --- collect -------------------------------------------------------------------


def collect(seed: Path) -> None:
    with seed.open(newline="", encoding="utf-8") as handle:
        companies = [row for row in csv.DictReader(handle) if row["board"] in ADAPTERS]
    client = HttpClient(EVAL / "http")
    urls = [ADAPTERS[c["board"]].api_url(c["token"]) for c in companies]
    print(f"Fetching {len(urls)} boards (cached under .eval/http)...", file=sys.stderr)
    results = client.fetch_many(urls)
    out = EVAL / "jobs.jsonl"
    count = failures = 0
    with out.open("w", encoding="utf-8") as handle:
        for company, result in zip(companies, results, strict=True):
            if not result.ok:
                failures += 1
                continue
            try:
                jobs = ADAPTERS[company["board"]].parse(
                    result.response.json(), company["token"], company["name"]
                )
            except Exception:
                failures += 1
                continue
            for job in jobs:
                count += 1
                record = {
                    "board": job.board,
                    "company": job.company,
                    "title": job.title,
                    "locations": list(job.locations),
                    "workplace": job.workplace,
                    "pay": [p.__dict__ for p in job.pay],
                    "pay_text": job.pay_text,
                }
                handle.write(json.dumps(record) + "\n")
    print(f"Wrote {count} jobs to {out} ({failures} boards failed).", file=sys.stderr)


def load_jobs() -> list[dict]:
    with (EVAL / "jobs.jsonl").open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle]


def to_job(record: dict) -> Job:
    return Job(
        board=record["board"],
        board_token="eval",
        external_id="eval",
        company=record["company"],
        title=record["title"],
        url="https://example.com/eval",
        locations=tuple(record["locations"]),
        workplace=record["workplace"],
        pay=tuple(pay.Pay(**p) for p in record["pay"]),
        pay_text=record["pay_text"],
    )


# --- sample --------------------------------------------------------------------


def _write(name: str, items: list[dict]) -> None:
    folder = EVAL / "sample"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"{name}.jsonl").open("w", encoding="utf-8") as handle:
        for item in items:
            handle.write(json.dumps(item) + "\n")
    print(f"  {name}: {len(items)}", file=sys.stderr)


def _taken(folders: list[Path]) -> dict[str, set]:
    """What earlier samples drew, so a fresh sample is independent of them."""
    taken: dict[str, set] = defaultdict(set)
    for folder in folders:
        for name, key in (
            ("titles", lambda i: i["title"]),
            ("locations", lambda i: (i["location"], i["workplace"] or "")),
            ("pay", lambda i: (i["company"], i["pay_text"], json.dumps(i["pay"]))),
            ("merges", lambda i: tuple(i["titles"])),
        ):
            path = folder / "sample" / f"{name}.jsonl"
            if path.exists():
                with path.open(encoding="utf-8") as handle:
                    taken[name] |= {key(json.loads(line)) for line in handle}
    return taken


def sample(
    n_titles: int, n_locations: int, n_pay: int, n_merges: int, seed: int, exclude: list[Path]
) -> None:
    rng = random.Random(seed)
    jobs = load_jobs()
    taken = _taken(exclude)

    titles = sorted({j["title"] for j in jobs} - taken["titles"])
    picked = rng.sample(titles, min(n_titles, len(titles)))

    places = sorted(
        {(" | ".join(j["locations"]), j["workplace"] or "") for j in jobs if j["locations"]}
        - taken["locations"]
    )
    picked_places = rng.sample(places, min(n_locations, len(places)))

    with_pay = [
        j
        for j in jobs
        if (j["pay_text"] or j["pay"])
        and (j["company"], j["pay_text"], json.dumps(j["pay"])) not in taken["pay"]
    ]
    picked_pay = rng.sample(with_pay, min(n_pay, len(with_pay)))

    # Titles at one company that the duplicate check would treat as one role.
    groups: dict[tuple[str, str], set[str]] = defaultdict(set)
    for j in jobs:
        groups[(model.company_key(j["company"]), model.title_key(j["title"]))].add(j["title"])
    merges = [sorted(g) for g in groups.values() if len(g) > 1]
    merges = [g for g in merges if tuple(g) not in taken["merges"]]
    picked_merges = rng.sample(merges, min(n_merges, len(merges)))

    print("Sampled:", file=sys.stderr)
    _write("titles", [{"id": f"t{i}", "title": t} for i, t in enumerate(picked)])
    _write(
        "locations",
        [
            {"id": f"l{i}", "location": loc, "workplace": wp or None}
            for i, (loc, wp) in enumerate(picked_places)
        ],
    )
    _write(
        "pay",
        [
            {"id": f"p{i}", "company": j["company"], "pay_text": j["pay_text"], "pay": j["pay"]}
            for i, j in enumerate(picked_pay)
        ],
    )
    _write("merges", [{"id": f"m{i}", "titles": g} for i, g in enumerate(picked_merges)])


# --- score ---------------------------------------------------------------------


def _labels(name: str) -> dict[str, dict]:
    path = EVAL / "labels" / f"{name}.jsonl"
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as handle:
        return {row["id"]: row for row in map(json.loads, handle)}


def _sample(name: str) -> list[dict]:
    with (EVAL / "sample" / f"{name}.jsonl").open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle]


class Tally:
    def __init__(self) -> None:
        self.counts: Counter[str] = Counter()
        self.misses: list[str] = []

    def add(self, expected: bool, got: bool, note: str) -> None:
        key = {(True, True): "tp", (False, False): "tn", (True, False): "fn", (False, True): "fp"}
        self.counts[key[(expected, got)]] += 1
        if expected != got:
            kind = "MISSED (dropped but wanted)" if expected else "WRONGLY KEPT"
            self.misses.append(f"{kind}: {note}")

    def line(self, name: str) -> str:
        c = self.counts
        recall = c["tp"] / (c["tp"] + c["fn"]) if c["tp"] + c["fn"] else 1.0
        precision = c["tp"] / (c["tp"] + c["fp"]) if c["tp"] + c["fp"] else 1.0
        return (
            f"| {name} | {recall:.0%} | {precision:.0%} | {c['fn']} | {c['fp']} | "
            f"{sum(c.values())} |"
        )


def _rate(hit: int, total: int) -> str:
    return f"{hit / total:.0%}" if total else "n/a"


def _score_titles(labels: dict[str, dict]) -> list[str]:
    """Each profile's titles by tier, and recall and precision once checks are judged.

    Loose matches are judged by Claude. Two runs bound that judgment: an
    oracle that answers as the labels do, and keeping every check, which is
    how titles were matched before checks existed. Both keep every wanted
    title, so they share a recall. Dropping every check shows what a
    phrase-only rule would give.
    """
    out = [
        "## Titles",
        "",
        "Tiers: right / labeled in each (a match or check is right when wanted, no when not).",
        "",
        "| Profile | Match | Check | No | Recall | Precision, checks judged | "
        "Precision, all checks kept (as before) | Recall, phrase only |",
        "|---|---|---|---|---|---|---|---|",
    ]
    details = []
    total: Counter[str] = Counter()
    for profile, wanted in TITLE_PROFILES.items():
        c: Counter[str] = Counter()
        for item in _sample("titles"):
            label = labels.get(item["id"])
            if label is None or profile in label.get("unsure", []):
                continue
            expected = profile in label["fits"]
            tier, entry = filters.title_match(item["title"], wanted)
            c[(tier, expected)] += 1
            total[(tier, expected)] += 1
            if tier == filters.CHECK:
                verdict = "wanted" if expected else "not wanted"
                details.append(f"- {profile}: check, {verdict}: {item['title']} ({entry})")
            elif (tier == filters.MATCH) != expected:
                kind = "MISSED" if expected else "WRONGLY MATCHED"
                details.append(f"- {profile}: {kind}: {item['title']}")
        out.append(_title_row(profile, c))
    out += [_title_row("all profiles", total), "", *sorted(details), ""]
    return out


def _title_row(name: str, c: Counter) -> str:
    def tier(t: str, right_when: bool) -> str:
        n = c[(t, True)] + c[(t, False)]
        return f"{c[(t, right_when)]} / {n}"

    wanted = c[("match", True)] + c[("check", True)] + c[("no", True)]
    # Judged by an oracle: checks that are wanted are kept, the rest dropped.
    judged_kept = c[("match", True)] + c[("match", False)] + c[("check", True)]
    judged_hit = c[("match", True)] + c[("check", True)]
    all_kept = judged_kept + c[("check", False)]
    return (
        f"| {name} | {tier('match', True)} | {tier('check', True)} | {tier('no', False)} | "
        f"{_rate(judged_hit, wanted)} | {_rate(judged_hit, judged_kept)} | "
        f"{_rate(judged_hit, all_kept)} | {_rate(c[('match', True)], wanted)} |"
    )


PAY_FLOORS = (100_000, 150_000, 200_000)


def _score_pay(labels: dict[str, dict]) -> list[str]:
    """Pay scored by figures and by the decisions a floor makes with them.

    A figure the code marks doubtful is handed to Claude when it falls below
    the floor, so what matters is how often a role is dropped wrongly without
    that flag, how many are flagged, and how right the unflagged figures are.
    """
    rows = []
    default = prefs.Prefs()
    for item in _sample("pay"):
        label = labels.get(item["id"])
        if label is None:
            continue
        record = {
            "board": "eval", "company": item["company"], "title": "Eval",
            "locations": [], "workplace": None, "pay": item["pay"],
            "pay_text": item["pay_text"],
        }  # fmt: skip
        # Judge the figure in the posting's own currency, so non-USD parsing counts too.
        expected = label.get("base_yearly_max")
        currency = (label.get("ranges") or [{}])[0].get("currency") or "USD"
        wanted = replace(default, search=replace(default.search, currency=currency))
        figure = pay.figure(to_job(record), wanted)
        got = figure.yearly
        close = (expected is None and got is None) or (
            expected is not None and got is not None and abs(got - expected) <= 0.02 * expected
        )
        rows.append((item, expected, got, figure.certain, close, currency))

    total = len(rows)
    right = sum(r[4] for r in rows)
    flagged = [r for r in rows if not r[3]]
    unflagged = [r for r in rows if r[3]]
    out = [
        "## Pay",
        "",
        f"Yearly base figure within 2%: {right} of {total} ({_rate(right, total)}).",
        f"Flagged as doubtful: {len(flagged)} of {total} ({_rate(len(flagged), total)}), "
        f"{sum(not r[4] for r in flagged)} of them wrong.",
        f"Unflagged figures right: {sum(r[4] for r in unflagged)} of {len(unflagged)} "
        f"({_rate(sum(r[4] for r in unflagged), len(unflagged))}).",
        "",
        "Decisions at a floor, for postings labeled in US dollars. A role is wanted when its "
        "labeled figure reaches the floor or it states no base pay, which "
        "`keep_unlisted_pay` keeps.",
        "",
        "| Floor | Labeled | Dropped wrongly, unflagged | Dropped wrongly before | "
        "Asked (doubtful, below floor) | Dropped rightly |",
        "|---|---|---|---|---|---|",
    ]
    usd = [r for r in rows if r[5] == "USD"]
    for floor in PAY_FLOORS:
        silent = before = asked = right_drop = 0
        for _, expected, got, certain, _, _ in usd:
            wanted_role = expected is None or expected >= floor
            below = got is not None and got < floor
            before += below and wanted_role
            if below and not certain:
                asked += 1
            elif below:
                silent += wanted_role
                right_drop += not wanted_role
        out.append(f"| {floor:,} | {len(usd)} | {silent} | {before} | {asked} | {right_drop} |")
    out.append("")
    for item, expected, got, certain, close, _ in rows:
        if not close:
            text = item["pay_text"].replace("\n", " / ")[:160]
            flag = "flagged" if not certain else "NOT FLAGGED"
            out.append(f"- expected {expected}, got {got}, {flag}: {text}")
    out.append("")
    return out


def score() -> None:
    report = ["# Filter evaluation", ""]
    header = "| Profile | Recall | Precision | Missed | Wrongly kept | Labeled |"
    divider = "|---|---|---|---|---|---|"

    labels = _labels("titles")
    if labels:
        report += _score_titles(labels)

    labels = _labels("locations")
    if labels:
        report += ["## Locations", "", header, divider]
        details = []
        for profile, (settings, _) in LOCATION_PROFILES.items():
            where = prefs.from_dict({"location": settings}).location
            tally = Tally()
            for item in _sample("locations"):
                label = labels.get(item["id"])
                if label is None or label["keep"].get(profile) is None:
                    continue  # missing or unsure
                job = Job(
                    board="eval", board_token="eval", external_id="eval", company="Eval",
                    title="Eval", url="https://example.com/eval",
                    locations=tuple(item["location"].split(" | ")),
                    workplace=item["workplace"],
                )  # fmt: skip
                verdict = location.judge(job, where)
                note = f"{item['location']} [{item['workplace']}] -> code: {verdict.reason}"
                tally.add(bool(label["keep"][profile]), verdict.keep, note)
            report.append(tally.line(profile))
            details += [f"- {profile}: {m}" for m in tally.misses]
        report += ["", *details, ""]

    labels = _labels("pay")
    if labels:
        report += _score_pay(labels)

    labels = _labels("merges")
    if labels:
        wrong = [
            item["titles"]
            for item in _sample("merges")
            if item["id"] in labels and not labels[item["id"]]["same_role"]
        ]
        total = sum(1 for item in _sample("merges") if item["id"] in labels)
        report += [
            "## Duplicate merges",
            "",
            f"Merged as one role but labeled different: {len(wrong)} of {total}.",
            "",
            *[f"- {' / '.join(group)}" for group in wrong],
            "",
        ]

    out = EVAL / "report.md"
    out.write_text("\n".join(report), encoding="utf-8")
    print(out.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("collect", help="fetch every board in a seed list")
    p.add_argument("--seed", type=Path, default=ROOT / "jobsearch" / "data" / "seed_companies.csv")
    p = sub.add_parser("sample", help="draw the samples to label")
    p.add_argument("--titles", type=int, default=400)
    p.add_argument("--locations", type=int, default=300)
    p.add_argument("--pay", type=int, default=250)
    p.add_argument("--merges", type=int, default=80)
    p.add_argument("--random-seed", type=int, default=7)
    p.add_argument(
        "--exclude",
        type=Path,
        action="append",
        default=[],
        help="an earlier eval folder whose samples to leave out (repeat)",
    )
    p = sub.add_parser("score", help="compare the code with the labels")
    p.add_argument("--variants", type=Path, help="JSON of title lists per profile to use instead")
    sub.add_parser("profiles", help="print the profiles labelers judge against")
    args = parser.parse_args(argv)

    if args.command == "collect":
        collect(args.seed)
    elif args.command == "sample":
        sample(args.titles, args.locations, args.pay, args.merges, args.random_seed, args.exclude)
    elif args.command == "score":
        if args.variants:
            TITLE_PROFILES.update(json.loads(args.variants.read_text(encoding="utf-8")))
        score()
    else:
        print(json.dumps({"titles": TITLE_PROFILE_TEXT,
                          "locations": {k: v[1] for k, v in LOCATION_PROFILES.items()}},
                         indent=2))  # fmt: skip
        print(LABELS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
