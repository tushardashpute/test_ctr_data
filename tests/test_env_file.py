import os
import stat

import pytest

import ctr_env


def test_parse_handles_comments_quotes_export_and_inline_comment():
    text = "# c\nexport A=1\nB='two words'\nC=\"x=y\"\nD=plain # note\n\n"
    assert ctr_env.parse(text) == {"A": "1", "B": "two words", "C": "x=y", "D": "plain"}


def test_parse_rejects_bad_lines():
    with pytest.raises(ValueError):
        ctr_env.parse("no equals sign")
    with pytest.raises(ValueError):
        ctr_env.parse("1BAD=x")


def test_real_environment_wins_over_file(tmp_path, monkeypatch):
    f = tmp_path / "t.env"
    f.write_text("CTR_T_ONE=file\nCTR_T_TWO=file\n")
    f.chmod(0o600)
    monkeypatch.setenv("CTR_T_ONE", "real")
    monkeypatch.delenv("CTR_T_TWO", raising=False)
    applied = ctr_env.load_env_file(f)
    assert os.environ["CTR_T_ONE"] == "real" and os.environ["CTR_T_TWO"] == "file"
    assert applied == ["CTR_T_TWO"]
    monkeypatch.delenv("CTR_T_TWO")


def test_group_readable_file_is_refused(tmp_path):
    f = tmp_path / "t.env"
    f.write_text("CTR_T_X=1\n")
    f.chmod(0o644)
    if os.name == "posix":
        with pytest.raises(PermissionError):
            ctr_env.load_env_file(f)


def test_missing_file_is_a_clear_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        ctr_env.load_env_file(tmp_path / "nope.env")


def test_bootstrap_takes_flag_out_of_argv_and_uses_ctr_env_file(tmp_path, monkeypatch):
    f = tmp_path / "t.env"
    f.write_text("CTR_T_BOOT=yes\n")
    f.chmod(0o600)
    monkeypatch.delenv("CTR_T_BOOT", raising=False)
    argv = ["prog", "--batch-id", "B1", "--env-file", str(f)]
    assert ctr_env.bootstrap(argv) == str(f)
    assert argv == ["prog", "--batch-id", "B1"] and os.environ["CTR_T_BOOT"] == "yes"
    monkeypatch.delenv("CTR_T_BOOT")


def test_example_files_contain_no_real_secrets():
    from pathlib import Path

    for path in (Path(__file__).resolve().parents[1] / "config" / "env").glob("*.env.example"):
        for key, value in ctr_env.parse(path.read_text()).items():
            if "PASSWORD" in key:
                assert value.startswith("<"), (path.name, key)
