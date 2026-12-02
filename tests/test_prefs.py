import pytest

from jobsearch import managed, prefs


def load(tmp_path, text):
    path = tmp_path / "jobsearch.toml"
    path.write_text(text)
    return prefs.load(path)


def test_template_matches_code_defaults(tmp_path):
    loaded = load(tmp_path, managed.template("jobsearch.toml"))
    assert loaded == prefs.Prefs()
    assert loaded.warnings == ()


def test_empty_file_gives_defaults(tmp_path):
    assert load(tmp_path, "") == prefs.Prefs()


def test_user_values_override_defaults(tmp_path):
    loaded = load(
        tmp_path,
        '[search]\ntitles = ["Staff Engineer", "  "]\npay_floor = 180000\n'
        "[linkedin]\nbrowsing = true\n",
    )
    assert loaded.search.titles == ["Staff Engineer"]
    assert loaded.search.pay_floor == 180000
    assert loaded.linkedin.browsing is True
    assert loaded.limits == prefs.Limits()


def test_where_you_live_is_separate_from_where_you_work(tmp_path):
    loaded = load(
        tmp_path,
        '[location]\ncountry = "Canada"\nhome_region = "Ontario"\nhome_metro = "Ottawa"\n',
    )
    assert loaded.location.home_region == "Ontario"
    assert loaded.location.home_metro == "Ottawa"
    assert loaded.location.metros == []
    assert loaded.location.regions == []
    # Outside the US and Canada there's no table of regions to check against.
    assert load(tmp_path, '[location]\ncountry = "DE"\nhome_region = "Bavaria"\n').location


def test_unknown_keys_are_warnings(tmp_path):
    loaded = load(tmp_path, "[search]\npay_flor = 1\n[extras]\nx = 1\n")
    assert loaded.warnings == ("extras", "search.pay_flor")


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ('[search]\npay_floor = "lots"', "search.pay_floor must be a whole number"),
        ("[search]\npay_floor = true", "search.pay_floor must be a whole number"),
        ("[search]\npay_floor = -5", "can't be negative"),
        ('[search]\ntitles = "Engineer"', "must be a list of strings"),
        ("[limits]\napplications_per_company = 0", "must be at least 1"),
        ('[location]\nremote = "regions"', "must be one of anywhere, country, none"),
        ('[location]\nhome_region = "Ontario"', "isn't in US"),
        ('[location]\nhome_region = "Bavaria"', "isn't a state or province of US"),
        ('[location]\nhome_region = ["OH"]', "location.home_region must be a str"),
        ("search = 1", "[search] must be a table"),
        ("version = 99", "newer than this plugin"),
    ],
)
def test_invalid_values_are_reported(tmp_path, text, problem):
    with pytest.raises(prefs.PrefsError) as error:
        load(tmp_path, text)
    assert any(problem in p for p in error.value.problems)


def test_all_problems_are_reported_together(tmp_path):
    with pytest.raises(prefs.PrefsError) as error:
        load(tmp_path, '[search]\npay_floor = "x"\n[location]\nremote = "lax"\n')
    assert len(error.value.problems) == 2


def test_bad_toml_and_missing_file(tmp_path):
    with pytest.raises(prefs.PrefsError, match="isn't valid TOML"):
        load(tmp_path, "[search\n")
    with pytest.raises(prefs.PrefsError, match="doesn't exist"):
        prefs.load(tmp_path / "nope.toml")
