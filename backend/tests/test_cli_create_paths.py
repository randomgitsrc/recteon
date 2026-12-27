"""Tests for CLI explicit multi-file path flattening warning and --preserve-paths / --base-dir."""

from __future__ import annotations

import json
import os
from pathlib import Path

from click.testing import CliRunner

from recteon.cli import cli


def _make_sample_bundle(base: Path) -> Path:
    sample = base / "sample"
    (sample / "assets").mkdir(parents=True)
    (sample / "index.html").write_text(
        '<link rel="stylesheet" href="assets/style.css"><script src="assets/app.js"></script>',
        encoding="utf-8",
    )
    (sample / "assets" / "style.css").write_text("body { background: #f4f6f9; }", encoding="utf-8")
    (sample / "assets" / "app.js").write_text("console.log(42);", encoding="utf-8")
    return sample


def _isolated_env(tmp_path: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["HOME"] = str(tmp_path / "home")
    env["RECTEON_STORAGE__DATA_DIR"] = str(tmp_path / "data")
    env["RECTEON_STORAGE__DB_PATH"] = str(tmp_path / "recteon.db")
    env.pop("RECTEON_REMOTE__URL", None)
    return env


def test_explicit_nested_files_default_warns_about_flattening(tmp_path: Path) -> None:
    sample = _make_sample_bundle(tmp_path)
    runner = CliRunner()
    old_cwd = Path.cwd()
    os.chdir(sample)
    try:
        res = runner.invoke(
            cli,
            ["create", "index.html", "assets/style.css", "assets/app.js", "-s", "Flattened", "-j"],
            env=_isolated_env(tmp_path),
        )
    finally:
        os.chdir(old_cwd)

    assert res.exit_code == 0, res.output
    assert "flattened to basenames" in res.output
    assert "--preserve-paths" in res.output


def test_explicit_absolute_nested_files_default_warns_about_flattening(tmp_path: Path) -> None:
    sample = _make_sample_bundle(tmp_path)
    runner = CliRunner()
    env = _isolated_env(tmp_path)
    res = runner.invoke(
        cli,
        [
            "create",
            str(sample / "index.html"),
            str(sample / "assets" / "style.css"),
            str(sample / "assets" / "app.js"),
            "-s",
            "AbsFlattened",
            "-j",
        ],
        env=env,
    )

    assert res.exit_code == 0, res.output
    assert "flattened to basenames" in res.output
    assert "assets/style.css" in res.output
    assert "--preserve-paths" in res.output


def test_explicit_absolute_same_dir_files_do_not_warn(tmp_path: Path) -> None:
    sample = _make_sample_bundle(tmp_path)
    runner = CliRunner()
    env = _isolated_env(tmp_path)
    res = runner.invoke(
        cli,
        [
            "create",
            str(sample / "assets" / "style.css"),
            str(sample / "assets" / "app.js"),
            "-s",
            "SameDirAbs",
            "-j",
        ],
        env=env,
    )

    assert res.exit_code == 0, res.output
    assert "flattened to basenames" not in res.output


def test_explicit_mixed_relative_and_absolute_nested_files_warns(tmp_path: Path) -> None:
    sample = _make_sample_bundle(tmp_path)
    runner = CliRunner()
    old_cwd = Path.cwd()
    os.chdir(sample)
    try:
        res = runner.invoke(
            cli,
            [
                "create",
                "index.html",
                str(sample / "assets" / "app.js"),
                "-s",
                "MixedNested",
                "-j",
            ],
            env=_isolated_env(tmp_path),
        )
    finally:
        os.chdir(old_cwd)

    assert res.exit_code == 0, res.output
    assert "flattened to basenames" in res.output
    assert "assets/app.js" in res.output


def test_explicit_nested_files_with_preserve_paths_keeps_subdirectories(tmp_path: Path) -> None:
    sample = _make_sample_bundle(tmp_path)
    runner = CliRunner()
    env = _isolated_env(tmp_path)
    old_cwd = Path.cwd()
    os.chdir(sample)
    try:
        res = runner.invoke(
            cli,
            [
                "create",
                "index.html",
                "assets/style.css",
                "assets/app.js",
                "-s",
                "Preserved",
                "--preserve-paths",
                "--primary",
                "index.html",
                "-j",
            ],
            env=env,
        )
    finally:
        os.chdir(old_cwd)

    assert res.exit_code == 0, res.output
    assert "flattened to basenames" not in res.output
    payload = json.loads(res.output)
    slug = payload["slug"]

    get_res = runner.invoke(cli, ["get", slug, "-j"], env=env)
    assert get_res.exit_code == 0, get_res.output
    entry = json.loads(get_res.output)
    paths = sorted(f["path"] for f in entry["files"])
    assert paths == ["assets/app.js", "assets/style.css", "index.html"]


def test_explicit_nested_files_with_base_dir_from_outside_cwd(tmp_path: Path) -> None:
    sample = _make_sample_bundle(tmp_path)
    runner = CliRunner()
    env = _isolated_env(tmp_path)
    res = runner.invoke(
        cli,
        [
            "create",
            str(sample / "index.html"),
            str(sample / "assets" / "style.css"),
            str(sample / "assets" / "app.js"),
            "-s",
            "BaseDir",
            "--base-dir",
            str(sample),
            "-j",
        ],
        env=env,
    )
    assert res.exit_code == 0, res.output
    payload = json.loads(res.output)

    get_res = runner.invoke(cli, ["get", payload["slug"], "-j"], env=env)
    assert get_res.exit_code == 0, get_res.output
    entry = json.loads(get_res.output)
    paths = sorted(f["path"] for f in entry["files"])
    assert paths == ["assets/app.js", "assets/style.css", "index.html"]


def test_single_file_create_does_not_emit_flattening_warning(tmp_path: Path) -> None:
    sample = _make_sample_bundle(tmp_path)
    runner = CliRunner()
    old_cwd = Path.cwd()
    os.chdir(sample)
    try:
        res = runner.invoke(
            cli,
            ["create", "assets/style.css", "-s", "Single file", "-j"],
            env=_isolated_env(tmp_path),
        )
    finally:
        os.chdir(old_cwd)

    assert res.exit_code == 0, res.output
    assert "flattened to basenames" not in res.output
