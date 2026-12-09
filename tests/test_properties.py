"""Property-based tests using Hypothesis."""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from epanet_inp_check import check_text, diff_networks, parse_inp, write_inp
from epanet_inp_check.epanet_tokens import epanet_option_tokens
from tests.conftest import build_minimal_inp


@settings(max_examples=50)
@given(st.text(max_size=400))
def test_parser_and_checker_never_crash_on_arbitrary_text(text: str) -> None:
    parsed = parse_inp(text)
    assert parsed.network is not None
    report = check_text(text)
    assert report.filename == "<memory>"
    # Determinism: checking the same text twice produces identical findings.
    assert report.model_dump() == check_text(text).model_dump()


@settings(max_examples=60)
@given(st.text(max_size=200))
def test_epanet_option_tokens_terminates_and_matches_invariants(line: str) -> None:
    tokens, unterminated = epanet_option_tokens(line)
    assert isinstance(tokens, list)
    assert isinstance(unterminated, bool)
    # Tokens never include comment text after an unquoted semicolon.
    if ";" in line and '"' not in line.split(";", 1)[0]:
        comment_part = line.split(";", 1)[1].strip()
        if comment_part and comment_part not in line.split(";", 1)[0]:
            assert comment_part not in tokens


@settings(max_examples=40)
@given(
    elev=st.floats(min_value=-100.0, max_value=2000.0, allow_nan=False, allow_infinity=False),
    demand=st.floats(min_value=0.0, max_value=500.0, allow_nan=False, allow_infinity=False),
    length=st.floats(min_value=1.0, max_value=5000.0, allow_nan=False, allow_infinity=False),
    diam=st.floats(min_value=10.0, max_value=2000.0, allow_nan=False, allow_infinity=False),
    rough=st.floats(min_value=20.0, max_value=160.0, allow_nan=False, allow_infinity=False),
)
def test_valid_network_roundtrips_and_self_diffs_equivalent(
    elev: float, demand: float, length: float, diam: float, rough: float
) -> None:
    inp = build_minimal_inp(
        units="LPS",
        junctions=f" J1\t{elev!r}\t{demand!r}",
        pipes=f" P1\tR1\tJ1\t{length!r}\t{diam!r}\t{rough!r}\t0\tOPEN",
    )
    res1 = parse_inp(inp)
    assert not res1.has_errors
    rewritten = write_inp(res1.network)
    res2 = parse_inp(rewritten)
    assert not res2.has_errors
    d = diff_networks(res1.network, res2.network)
    assert d.is_equivalent
