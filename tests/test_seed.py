import re

import pytest

from jobsearch import model, seed


@pytest.fixture(scope="module")
def companies():
    return seed.load()


def test_list_is_a_useful_size(companies):
    assert len(companies) >= 200


def test_boards_have_a_stable_public_api(companies):
    assert {c.board for c in companies} <= {"greenhouse", "lever", "ashby"}


def test_no_blank_fields(companies):
    for company in companies:
        assert all(getattr(company, column) for column in seed.COLUMNS), company


def test_fields_have_no_stray_whitespace():
    for line in seed.read_text().splitlines():
        assert line == line.strip()
        assert all(field == field.strip() for field in line.split(","))


def test_board_and_token_are_unique(companies):
    seen = [(c.board, c.token.lower()) for c in companies]
    duplicates = {key for key in seen if seen.count(key) > 1}
    assert not duplicates


def test_company_keys_are_unique(companies):
    # The tracker matches companies by key, so two rows with one key would merge.
    keys = [model.company_key(c.name) for c in companies]
    duplicates = {key for key in keys if keys.count(key) > 1}
    assert not duplicates


def test_tokens_have_no_url_parts(companies):
    for company in companies:
        assert not re.search(r"[/?#:\s]", company.token), company


def test_sorted_by_name(companies):
    names = [c.name for c in companies]
    assert names == sorted(names, key=str.casefold)


def test_parse_rejects_a_wrong_header():
    with pytest.raises(ValueError, match="header"):
        seed.parse("name,board\nInitech,greenhouse\n")


def test_parse_rejects_a_short_row():
    with pytest.raises(ValueError, match="line 2"):
        seed.parse("name,board,token\nInitech,greenhouse\n")


def test_parse_reads_records():
    records = seed.parse("name,board,token\nInitech,lever,initech\n")
    assert records == [seed.SeedCompany("Initech", "lever", "initech")]
