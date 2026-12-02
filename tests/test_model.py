import pytest

from jobsearch import model


@pytest.mark.parametrize(
    ("current", "target"),
    [
        ("found", "approved"),
        ("found", "applied"),
        ("applied", "interview"),
        ("found", "skipped"),
        ("approved", "skipped"),
        ("interview", "rejected"),
        ("applied", "no_response"),
        ("screen", "no_response"),
        ("interview", "no_response"),
        ("no_response", "screen"),
        ("skipped", "approved"),
    ],
)
def test_allowed_moves(current, target):
    model.check_move(current, target, correction=False)


@pytest.mark.parametrize(
    ("current", "target"),
    [
        ("applied", "found"),
        ("interview", "applied"),
        ("rejected", "interview"),
        ("withdrawn", "applied"),
        ("applied", "skipped"),
        ("found", "no_response"),
    ],
)
def test_moves_that_need_a_correction(current, target):
    with pytest.raises(model.InvalidMove, match="--correct"):
        model.check_move(current, target, correction=False)
    model.check_move(current, target, correction=True)


def test_same_status_and_unknown_status_are_refused():
    with pytest.raises(model.InvalidMove, match="already"):
        model.check_move("applied", "applied", correction=True)
    with pytest.raises(model.InvalidMove, match="unknown status"):
        model.check_move("applied", "ghosted", correction=True)


def test_check_choice_names_the_allowed_values():
    model.check_choice("fit", None, model.FITS)
    with pytest.raises(ValueError, match="fit must be one of strong, good, stretch, not 'great'"):
        model.check_choice("fit", "great", model.FITS)


def test_every_status_can_be_reached_and_closed_ones_are_terminal_or_reopen():
    reachable = {"found"}
    for status in model.STATUSES:
        reachable |= model.allowed_moves(status)
    assert reachable == set(model.STATUSES)
    for status in ("rejected", "withdrawn"):
        assert model.allowed_moves(status) == set()


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Acme, Inc.", "ACME"),
        ("Initech LLC", "initech"),
        ("Café Labs", "Cafe Labs"),
        ("Smith & Sons Co.", "smith and sons"),
    ],
)
def test_company_keys_match(a, b):
    assert model.company_key(a) == model.company_key(b)


def test_company_key_never_empty():
    assert model.company_key("Inc.") == "inc"


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Sr. Software Engineer", "Senior Software Engineer"),
        ("Software Engineer, Payments", "software engineer - payments"),
        ("Engineering Mgr", "Engineering Manager"),
        ("Front-End Engineer", "Frontend Engineer"),
        ("Head of Solutions Engineering", "Head Solution Engineering"),
        ("Mobile Apps Engineer", "Mobile App Engineer"),
        ("Snr. Sales Ops Rep", "Senior Sales Operations Representative"),
        ("Ingénieur Logiciel", "Ingenieur logiciel"),
        ("Ingénieur\tLogiciel", "Ingenieur logiciel"),
        ("\uff33\uff32 Engineer", "Sr Engineer"),  # full-width letters
        ("Straße Lead", "Strasse Lead"),
        ("シニアエンジニア \uff08東京\uff09", "シニアエンジニア(東京)"),  # full-width brackets
        ("Engineer, Staff+", "Engineer (Staff+)"),
    ],
)
def test_title_keys_match(a, b):
    assert model.title_key(a) == model.title_key(b)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        # Different roles at one company whose difference is written in another
        # script. Dropping non-Latin letters used to merge each pair into one.
        ("Office Coordinator", "Office Coordinator (계약직)"),
        ("[물류] Program Manager", "[결제] Program Manager"),
        ("[Ops] Data Analyst (물류 운영)", "[Ops] Data Analyst (재무 분석)"),
        ("シニアエンジニア", "テクニカルサポート"),
        ("Field Engineer — 大阪", "Field Engineer — 東京"),
        ("Инженер-программист", "Аналитик данных"),
        # Marks that are part of a letter outside Latin stay.
        ("カード担当", "ガード担当"),
        ("Старший инженер", "Старшии инженер"),
        # A plus after a word is a level or a language.
        ("Staff+ Software Engineer", "Staff Software Engineer"),
        ("Enterprise+ Account Executive", "Enterprise Account Executive"),
        ("C++ Developer", "C Developer"),
        # Initialisms of phrases are not expanded any more.
        ("SWE", "Software Engineer"),
        ("SRE II", "Site Reliability Engineer II"),
        # A three-letter word ending in s is not a plural.
        ("iOS Engineer", "IO Engineer"),
    ],
)
def test_title_keys_keep_these_apart(a, b):
    assert model.title_key(a) != model.title_key(b)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Design + Research Lead", "Design Research Lead"),
        ("+ Data Analyst", "Data Analyst"),
    ],
)
def test_a_plus_not_after_a_word_is_ignored(a, b):
    assert model.title_key(a) == model.title_key(b)


def test_keys_are_never_empty():
    for text in ("The", "+", "★", "—", "株式会社"):
        assert model.title_key(text)
        assert model.company_key(text)
        assert model.name_key(text)
    assert model.title_key("★") != model.title_key("☆")


def test_names_in_any_script_keep_their_letters():
    assert model.name_key("José Müller") == "jose muller"
    assert model.name_key("山田 太郎") == "山田 太郎"
    assert model.name_key("山田 太郎") != model.name_key("田中 花子")
    assert model.company_key("株式会社サンプル") != model.company_key("株式会社テスト")


def test_url_key_drops_tracking_but_keeps_job_ids():
    assert model.url_key("http://www.Example.com/jobs/1/?utm_source=x#apply") == (
        "https://example.com/jobs/1"
    )
    assert model.url_key("https://example.com/careers?gh_jid=1") != model.url_key(
        "https://example.com/careers?gh_jid=2"
    )
    assert model.url_key("https://example.com/c?b=2&a=1") == model.url_key(
        "https://example.com/c?a=1&b=2"
    )
    assert model.url_key("https://example.com/jobs/R104X") != model.url_key(
        "https://example.com/jobs/R104"
    )


def test_title_keys_keep_different_roles_apart():
    assert model.title_key("Software Engineer") != model.title_key("Senior Software Engineer")
    assert model.title_key("Backend Engineer") != model.title_key("Frontend Engineer")
