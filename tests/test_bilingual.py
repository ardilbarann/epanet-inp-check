"""Bilingual EN/TR parity tests across all finding classes."""

from __future__ import annotations

import codecs

from epanet_inp_check import check_bytes, check_text
from tests.conftest import build_minimal_inp


def test_all_corpus_findings_have_distinct_nonempty_en_and_tr() -> None:
    corpus_22 = [
        # BOM + UNITS SI + bad pipe + missing pattern + self loop + unreachable + negative demand
        codecs.BOM_UTF8
        + build_minimal_inp(
            units="SI",
            junctions=" J1\t10\t-5\tNO_PAT\n J2\t10\t5\n J_ISO\t10\t0",
            pipes=(
                " P1\tR1\tJ1\t-10\t0\t5\t0\tOPEN\n"
                " P2\tJ1\tJ1\t100\t12\t100\t0\tOPEN\n"
                " P3\tJ1\tMISSING\t100\t12\t100\t0\tBADSTAT"
            ),
            pumps=" PU1\tR1\tJ1\tHEAD\tNO_CURVE\n PU2\tR1\tJ1",
            tanks=" T1\t50\t20\t5\t10\t12\t0\n T2\t50\t5\t10\t2\t12\t0",
            extra_options=(
                " Demand 1.51\n"
                " Specific 0.8\n"
                " Unbalanced 10\n"
                " Quality Trace\n"
                " FLOW_UNITS LPS\n"
                " DEMAND_MULTIPLIER 2\n"
                " Backflow Allowed NO\n"
                " Pressure BAR"
            ),
            valves=" V1\tR1\tJ1\t12\tPCV\t50\t0\tC1",
            extra_sections=(
                "[DEMANDS]\n J1\t10\n MULTIPLY\t1.5\n\n"
                "[LEAKAGE]\n P1\t0.1\t1.0\n\n"
                "[CONTROLS]\n LINK P1 CLOSED AT TIME 1 DISABLED\n\n"
                "[TAGS]\n NODE J1 Z1"
            ),
        ).encode("utf-8"),
        # Line-break discrepancy + quoted section header + pressure ignored + ID too long
        (
            build_minimal_inp(
                units="GPM",
                junctions=f" {'ş' * 16}\t10\t5",
                pipes=f" P1\tR1\t{'ş' * 16}\t100\t12\t100\t0\tOPEN",
                extra_options=" Pressure KPA",
                coordinates=f' {"ş" * 16}\t0\t0\n R1\t10\t0\n "[OPTIONS]"',
            )
            .replace(" Units\tGPM", " Units\rGPM")
            .encode("utf-8")
        ),
        # CP1254 encoded model
        build_minimal_inp(
            junctions=" Çankaya\t10\t5",
            pipes=" P1\tR1\tÇankaya\t100\t12\t100\t0\tOPEN",
            coordinates=" Çankaya\t0\t0\n R1\t10\t0",
        ).encode("cp1254"),
    ]

    all_findings = []
    for raw in corpus_22:
        all_findings.extend(check_bytes(raw, target="2.2").findings)

    # Also collect target 2.3 findings
    inp_23 = build_minimal_inp(
        units="LPS",
        junctions=" J1\t10\t1,5",
        pipes=" P1\tR1\tJ1\t100\t150\t0\t0\tOPEN\n P2\tJ1\tJ1\t100\t150\t100\t0\tOPEN",
        extra_sections="[DEMANDS]\n MULTIPLY\t1.2",
    )
    all_findings.extend(check_text(inp_23, target="2.3").findings)

    assert len(all_findings) >= 25
    seen_codes = {f.code for f in all_findings}
    assert len(seen_codes) >= 18

    for f in all_findings:
        assert f.message_en.strip(), f"{f.code} has empty English message"
        assert f.message_tr.strip(), f"{f.code} has empty Turkish message"
        assert f.message_en != f.message_tr, f"{f.code} has identical EN and TR messages"
        assert f.message("en") == f.message_en
        assert f.message("tr") == f.message_tr
