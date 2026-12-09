"""Tests for deterministic INP decoding (UTF-8, BOM, CP1254, ISO-8859-9)."""

from __future__ import annotations

import codecs

import pytest

from epanet_inp_check import UndecodableUploadError, check_bytes, decode_inp
from tests.conftest import build_minimal_inp


def test_utf8_ascii_and_turkish() -> None:
    text = build_minimal_inp(junctions=" Kağıthane\t10\t5", pipes=" P1\tR1\tKağıthane\t100\t12\t100\t0\tOPEN", coordinates=" Kağıthane\t10\t0\n R1\t0\t0")
    decoded = decode_inp(text.encode("utf-8"))
    assert decoded.encoding == "utf-8"
    assert not decoded.had_bom
    assert not decoded.declared
    assert "Kağıthane" in decoded.text


def test_utf8_bom_flagged_by_checker() -> None:
    raw = codecs.BOM_UTF8 + build_minimal_inp().encode("utf-8")
    decoded = decode_inp(raw)
    assert decoded.encoding == "utf-8-sig"
    assert decoded.had_bom

    report = check_bytes(raw)
    codes = [f.code for f in report.findings]
    assert "W_UTF8_BOM" in codes
    bom_finding = next(f for f in report.findings if f.code == "W_UTF8_BOM")
    assert bom_finding.line_no == 1


def test_cp1254_autodetect_and_info_finding() -> None:
    text = build_minimal_inp(
        junctions=" Şişli\t10\t5",
        pipes=" P1\tR1\tŞişli\t100\t12\t100\t0\tOPEN",
        coordinates=" Şişli\t10\t0\n R1\t0\t0",
    )
    raw = text.encode("cp1254")
    decoded = decode_inp(raw)
    assert decoded.encoding == "cp1254"
    assert not decoded.declared
    assert "Şişli" in decoded.text

    report = check_bytes(raw)
    assert report.encoding == "cp1254"
    assert any(f.code == "I_ENCODING_DETECTED_CP1254" for f in report.findings)


def test_declared_iso_8859_9_and_invalid_encoding() -> None:
    raw = build_minimal_inp(junctions=" Çankaya\t10\t5").encode("iso-8859-9")
    decoded = decode_inp(raw, declared_encoding="iso-8859-9")
    assert decoded.encoding == "iso-8859-9"
    assert decoded.declared

    with pytest.raises(UndecodableUploadError):
        decode_inp(raw, declared_encoding="utf-8")

    with pytest.raises(UndecodableUploadError):
        decode_inp(b"[TITLE]\n", declared_encoding="latin-99")


def test_undecodable_bytes_raise_error() -> None:
    # 0x81 is unassigned in CP1254 and invalid as a standalone UTF-8 byte.
    with pytest.raises(UndecodableUploadError) as exc_info:
        decode_inp(b"\x81\x8d\x8f")
    assert "utf-8" in str(exc_info.value)
    assert "cp1254" in str(exc_info.value)
