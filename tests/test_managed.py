import pytest

from jobsearch import managed
from jobsearch.commands.workspace import initialize

BEGIN, END = managed.CLAUDE_BEGIN, managed.CLAUDE_END


def test_block_is_added_at_top_and_user_text_kept():
    result = managed.apply_block("# Mine\nkeep me\n", BEGIN, "managed", END, at_top=True)
    assert result.startswith(BEGIN)
    assert result.endswith("# Mine\nkeep me\n")


def test_block_is_replaced_in_place():
    first = managed.apply_block("above\n", BEGIN, "old", END, at_top=False)
    edited = "intro\n" + first + "outro\n"
    result = managed.apply_block(edited, BEGIN, "new", END, at_top=False)
    assert "old" not in result
    assert result.startswith("intro\nabove\n")
    assert result.endswith(f"{BEGIN}\nnew\n{END}\noutro\n")


@pytest.mark.parametrize(
    "text",
    [f"{BEGIN}\nno end\n", f"{END}\n{BEGIN}\n", f"{BEGIN}\n{END}\n{BEGIN}\n{END}\n"],
)
def test_damaged_markers_are_not_overwritten(text):
    with pytest.raises(managed.ManagedFileError, match="damaged"):
        managed.apply_block(text, BEGIN, "x", END, at_top=True)


def test_init_is_idempotent_and_keeps_user_files(tmp_path):
    (tmp_path / "CLAUDE.md").write_text("# My rules\nUse my voice.\n")
    (tmp_path / ".gitignore").write_text("notes/\n")
    first = initialize(tmp_path)
    assert "created jobsearch.toml" in first
    assert "Use my voice." in (tmp_path / "CLAUDE.md").read_text()
    assert (tmp_path / ".gitignore").read_text().startswith("notes/\n")
    assert initialize(tmp_path) == []


def test_init_never_overwrites_preferences(tmp_path):
    (tmp_path / "jobsearch.toml").write_text("[search]\npay_floor = 150000\n")
    initialize(tmp_path)
    assert (tmp_path / "jobsearch.toml").read_text() == "[search]\npay_floor = 150000\n"


def test_init_leaves_claude_code_settings_alone(tmp_path):
    initialize(tmp_path)
    assert not (tmp_path / ".claude").exists()
