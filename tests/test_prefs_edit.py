import tomllib

import pytest

from jobsearch import managed, prefs, prefs_edit

TEMPLATE = managed.template("jobsearch.toml")


def test_set_replaces_one_line_and_keeps_comments(tmp_path):
    path = tmp_path / "jobsearch.toml"
    path.write_text(TEMPLATE)
    loaded = prefs_edit.update(path, "search.pay_floor", 185000)
    assert loaded.search.pay_floor == 185000
    after = path.read_text()
    assert after.count("\n") == TEMPLATE.count("\n")
    assert "# Lowest base pay you'll consider" in after


def test_lists_and_strings_round_trip(tmp_path):
    path = tmp_path / "jobsearch.toml"
    path.write_text(TEMPLATE)
    titles = ["Software Engineer", 'Backend "Platform" Engineer', "Ingénieur logiciel"]
    loaded = prefs_edit.update(path, "search.titles", titles)
    assert loaded.search.titles == titles
    prefs_edit.update(path, "location.country", "CA")
    assert tomllib.loads(path.read_text())["location"]["country"] == "CA"


def test_multi_line_arrays_are_replaced_whole(tmp_path):
    path = tmp_path / "jobsearch.toml"
    path.write_text('[search]\ntitles = [\n  "A",\n  "B",\n]\npay_floor = 1\n')
    prefs_edit.update(path, "search.titles", ["C"])
    assert path.read_text() == '[search]\ntitles = ["C"]\npay_floor = 1\n'


def test_missing_key_and_section_are_added(tmp_path):
    path = tmp_path / "jobsearch.toml"
    path.write_text('[search]\npay_floor = 1\n\n[location]\ncountry = "US"\n')
    prefs_edit.update(path, "search.currency", "EUR")
    prefs_edit.update(path, "companies.skip", ["Initech"])
    data = tomllib.loads(path.read_text())
    assert data["search"] == {"pay_floor": 1, "currency": "EUR"}
    assert data["companies"]["skip"] == ["Initech"]


def test_invalid_changes_leave_the_file_alone(tmp_path):
    path = tmp_path / "jobsearch.toml"
    path.write_text(TEMPLATE)
    with pytest.raises(prefs.PrefsError, match="must be one of"):
        prefs_edit.update(path, "location.remote", "yolo")
    with pytest.raises(prefs.PrefsError, match="isn't a preference"):
        prefs_edit.update(path, "search.pay_flor", 1)
    with pytest.raises(prefs.PrefsError, match="isn't a preference"):
        prefs_edit.update(path, "locaton.metros", ["Austin"])
    assert path.read_text() == TEMPLATE


def test_current_reads_a_value():
    assert prefs_edit.current(prefs.Prefs(), "limits.applications_per_company") == 2
    with pytest.raises(prefs.PrefsError):
        prefs_edit.current(prefs.Prefs(), "nope.nothing")


def test_a_hash_inside_a_string_doesnt_end_the_value(tmp_path):
    path = tmp_path / "jobsearch.toml"
    path.write_text(
        "[search]\n"
        'titles = [\n  "Backend Engineer",\n  "C# Developer", \'.NET/C# [lead]\']  # mine\n'
        "pay_floor = 150000\n\n"
        '[location]\nmetros = ["Columbus"]\n'
    )
    loaded = prefs_edit.update(path, "search.titles", ["Backend Engineer"])
    assert loaded.search.titles == ["Backend Engineer"]
    assert loaded.search.pay_floor == 150000
    assert loaded.location.metros == ["Columbus"]


def test_multi_line_strings_are_replaced_whole(tmp_path):
    path = tmp_path / "jobsearch.toml"
    path.write_text('[search]\ncurrency = """\nUSD # not a comment\n"""\npay_floor = 1\n')
    prefs_edit.update(path, "search.currency", "EUR")
    assert path.read_text() == '[search]\ncurrency = "EUR"\npay_floor = 1\n'


def test_a_change_to_any_other_key_is_refused(tmp_path, monkeypatch):
    path = tmp_path / "jobsearch.toml"
    path.write_text('[search]\npay_floor = 1\n\n[location]\ncountry = "US"\n')
    dropped = "[search]\npay_floor = 2\n"
    monkeypatch.setattr(prefs_edit, "set_value", lambda text, dotted, value: dropped)
    with pytest.raises(prefs.PrefsError, match=r"also change location\.country"):
        prefs_edit.update(path, "search.pay_floor", 2)
    assert "country" in path.read_text()
