"""Unit tests for the EPANET token registry and line tokeniser."""

from __future__ import annotations

import ast
from pathlib import Path

from epanet_inp_check.epanet_tokens import (
    FLOW_UNIT_SI_ALIAS,
    TOKEN_REGISTRY,
    any_quoted_token_abuts_text,
    canonical,
    epanet_option_tokens,
    first_quoted_token_abuts_text,
    is_known_section,
    keyword_of,
    resolve,
    resolve_last,
    section_name,
    validate_registry,
)

DIFF_TEST_FILE = Path(__file__).resolve().parent / "test_engine_differential.py"


def test_registry_invariants_are_sound() -> None:
    assert validate_registry() == []


def test_prefix_and_whole_matching() -> None:
    assert canonical("flow_units", "LPSX") == "LPS"
    assert canonical("flow_units", "SI") == "LPS"
    assert canonical("flow_units", "SIX") == "LPS"
    assert keyword_of("flow_units", "SI") == FLOW_UNIT_SI_ALIAS
    assert canonical("flow_units", "S") is None

    assert canonical("headloss_formula", "D-WEISBACH") == "D-W"
    assert canonical("headloss_formula", "DW") is None

    assert canonical("link_status", "CLOSED-VALVE") == "CLOSED"
    assert canonical("link_status", "CLOS") is None

    assert canonical("valve_type", "PRV-STATION") == "PRV"
    assert canonical("valve_type", "PR") is None

    assert section_name("[OPTIONS] trailing text") == "OPTIONS"
    assert is_known_section("OPTIONS")
    assert not is_known_section("OPTION")
    assert not is_known_section("OPTIONSX")


def test_resolve_last_follows_last_wins() -> None:
    chosen = resolve_last("flow_units", ["GPM", "SI", "CMH"])
    assert chosen is not None and chosen.export_spelling == "CMH"

    chosen_si = resolve_last("flow_units", ["GPM", "SI"])
    assert chosen_si is not None and chosen_si.export_spelling == "LPS"


def test_epanet_option_tokens_rules() -> None:
    assert epanet_option_tokens('Spec "1 2 0.9" 0.5') == (["Spec", "1 2 0.9", "0.5"], False)
    assert epanet_option_tokens('Spec "1"2 0.7') == (["Spec", "1", "2", "0.7"], False)
    assert epanet_option_tokens('Spec "" 0.5') == (["Spec", "", "0.5"], False)
    assert epanet_option_tokens('Spec""ific 0.5 0.8') == (['Spec""ific', "0.5", "0.8"], False)
    assert epanet_option_tokens('Spec "unterminated') == (["Spec", "unterminated"], True)
    assert epanet_option_tokens("Units LPS ; comment") == (["Units", "LPS"], False)


def test_abutted_quoted_token_detection() -> None:
    assert first_quoted_token_abuts_text('"PRESSURE"KPA')
    assert not first_quoted_token_abuts_text('"PRESSURE" KPA')
    assert any_quoted_token_abuts_text('DEMAND "MODEL"PDA')
    assert not any_quoted_token_abuts_text('DEMAND "MODEL" PDA')


def test_every_family_has_nonempty_tokens_and_real_differential_tests() -> None:
    tree = ast.parse(DIFF_TEST_FILE.read_text(encoding="utf-8"))
    defined_tests = {
        node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)
    }
    for name, fam in TOKEN_REGISTRY.items():
        assert fam.tokens, f"family {name} has no tokens"
        for tok in fam.tokens:
            assert resolve(name, tok.keyword) == tok
        for test_name in fam.differential_tests:
            assert test_name in defined_tests, (
                f"TokenFamily {name!r} references missing differential test {test_name!r}"
            )
