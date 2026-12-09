"""Tests for the `inpcheck` CLI entry point."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from epanet_inp_check.cli import main
from tests.conftest import build_minimal_inp


def test_cli_check_clean_and_shorthand(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    f = tmp_path / "clean.inp"
    f.write_text(build_minimal_inp(units="LPS"), encoding="utf-8")

    # Explicit subcommand
    rc = main(["check", str(f)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "0 error(s)" in out

    # Shorthand `inpcheck FILE.inp`
    rc2 = main([str(f), "--lang", "tr"])
    assert rc2 == 0
    out2 = capsys.readouterr().out
    assert "0 hata" in out2


def test_cli_check_fail_on_and_formats(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    f = tmp_path / "warn.inp"
    f.write_text(build_minimal_inp(units="SI"), encoding="utf-8")

    # Warning only: exit 0 on --fail-on error, exit 1 on --fail-on warning
    assert main(["check", str(f), "--fail-on", "error"]) == 0
    capsys.readouterr()

    assert main(["check", str(f), "--fail-on", "warning", "--format", "sarif"]) == 1
    sarif_out = capsys.readouterr().out
    parsed = json.loads(sarif_out)
    assert parsed["version"] == "2.1.0"
    assert parsed["runs"][0]["results"][0]["ruleId"] == "W_UNITS_SI_ALIAS"

    assert main(["check", str(f), "--format", "json"]) == 0
    json_out = json.loads(capsys.readouterr().out)
    assert json_out["flow_units"] == "LPS"

    assert main(["check", str(f), "--format", "markdown", "--lang", "tr"]) == 0
    md_out = capsys.readouterr().out
    assert "| Satır |" in md_out


def test_cli_diff_subcommand_and_exit_code(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    a = tmp_path / "a.inp"
    b = tmp_path / "b.inp"
    a.write_text(build_minimal_inp(units="LPS", junctions=" J1\t10\t5"), encoding="utf-8")
    b.write_text(build_minimal_inp(units="LPS", junctions=" J1\t10\t9"), encoding="utf-8")

    assert main(["diff", str(a), str(b), "--format", "json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["is_equivalent"] is False

    assert main(["diff", str(a), str(b), "--exit-code"]) == 1
    capsys.readouterr()

    assert main(["diff", str(a), str(a), "--exit-code"]) == 0
    capsys.readouterr()

    # --target 2.3 on diff works cleanly for EPANET 2.3 PCV valves
    v23a = tmp_path / "v23a.inp"
    v23b = tmp_path / "v23b.inp"
    v23a.write_text(
        build_minimal_inp(
            units="LPS",
            valves=" V1\tR1\tJ1\t150\tPCV\t50\t0\tC1",
            extra_sections="[CURVES]\n C1\t0\t1",
        ),
        encoding="utf-8",
    )
    v23b.write_text(
        build_minimal_inp(
            units="LPS",
            valves=" V1\tR1\tJ1\t150\tPCV\t50\t0\tC1",
            extra_sections="[CURVES]\n C1\t0\t1",
        ),
        encoding="utf-8",
    )
    assert main(["diff", str(v23a), str(v23b), "--target", "2.3", "--exit-code"]) == 0
    capsys.readouterr()


def test_cli_error_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Missing file -> exit 2
    assert main(["check", str(tmp_path / "does_not_exist.inp")]) == 2
    assert "error reading" in capsys.readouterr().err

    # Undecodable binary file -> exit 2
    bad = tmp_path / "bad.inp"
    bad.write_bytes(b"\x81\x8d\x8f")
    assert main(["check", str(bad)]) == 2
    assert "error reading" in capsys.readouterr().err

    # Negative or NaN --float-tol -> exit 2
    good = tmp_path / "good.inp"
    good.write_text(build_minimal_inp(units="LPS"), encoding="utf-8")
    assert main(["diff", str(good), str(good), "--float-tol", "-0.1"]) == 2
    assert "--float-tol" in capsys.readouterr().err
    assert main(["diff", str(good), str(good), "--float-tol", "nan"]) == 2
    assert "--float-tol" in capsys.readouterr().err

    # Invalid CLI option -> exit 2
    assert main(["--not-a-valid-flag"]) == 2
    capsys.readouterr()
