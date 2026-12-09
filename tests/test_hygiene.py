"""Automated hygiene and privacy tests for the public open-source package."""

from __future__ import annotations

import importlib
import re
from pathlib import Path

from epanet_inp_check.epanet_tokens import RECOGNISERS

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = REPO_ROOT / "src"

INTERNAL_ID_RE = re.compile(
    r"\b(?:IMP|VAL|HYD|SEC|EDT|RUN|MCP|AIA|DMA|SCD|WLS|CMP|DES|VER|AUT|DEP|RPT|NAV|PRJ|ONB|PERF|OSS|ADR)-\d+\b"
    r"|\bD-\d+\b"
)
FORBIDDEN_WORDS_RE = re.compile(
    r"akarsu|this platform|bu platform|docs/specs/|docs/security/|FOUNDER_CHECKPOINT|"
    r"HYDRAULIC_CORRECTNESS_CONTRACT|TERMINOLOGY\.md",
    re.IGNORECASE,
)
CRASH_WORDING_RE = re.compile(
    r"\bSIGSEGV\b|signal[- ]5|ends the process|ended the process|abort the process|"
    r"buffer overflow|out-of-bounds|kills? the process|crash(?:es|ed|ing)?",
    re.IGNORECASE,
)


def _iter_src_files() -> list[Path]:
    return sorted(SRC_ROOT.rglob("*.py"))


def _iter_public_docs() -> list[Path]:
    candidates = [
        REPO_ROOT / "README.md",
        REPO_ROOT / "CONTRIBUTING.md",
        REPO_ROOT / "THIRD_PARTY_NOTICES.md",
        REPO_ROOT / "CITATION.cff",
        REPO_ROOT / "LICENSE",
        REPO_ROOT / "pyproject.toml",
    ]
    return [p for p in candidates if p.exists()]


def test_src_has_zero_internal_references() -> None:
    offenders: list[str] = []
    for path in _iter_src_files():
        text = path.read_text(encoding="utf-8")
        for line_no, line in enumerate(text.splitlines(), start=1):
            if m := INTERNAL_ID_RE.search(line):
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{line_no} internal ID {m.group(0)!r}")
            if m := FORBIDDEN_WORDS_RE.search(line):
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{line_no} forbidden phrase {m.group(0)!r}")
    assert not offenders, "Internal references leaked into src/:\n" + "\n".join(offenders)


def test_src_has_zero_crash_or_signal_wording() -> None:
    offenders: list[str] = []
    for path in _iter_src_files():
        text = path.read_text(encoding="utf-8")
        for line_no, line in enumerate(text.splitlines(), start=1):
            if m := CRASH_WORDING_RE.search(line):
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{line_no} crash wording {m.group(0)!r}")
    assert not offenders, "Process-crash wording found in src/:\n" + "\n".join(offenders)


def test_public_docs_have_zero_internal_references() -> None:
    offenders: list[str] = []
    for path in _iter_public_docs():
        text = path.read_text(encoding="utf-8")
        for line_no, line in enumerate(text.splitlines(), start=1):
            if m := INTERNAL_ID_RE.search(line):
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{line_no} internal ID {m.group(0)!r}")
            if m := FORBIDDEN_WORDS_RE.search(line):
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{line_no} forbidden phrase {m.group(0)!r}")
    assert not offenders, "Internal references leaked into docs:\n" + "\n".join(offenders)


def test_all_registered_recogniser_modules_exist_and_import() -> None:
    seen_modules = sorted({r.module for r in RECOGNISERS})
    assert seen_modules
    for mod_name in seen_modules:
        assert mod_name.startswith("epanet_inp_check."), f"unexpected module prefix: {mod_name}"
        importlib.import_module(mod_name)
