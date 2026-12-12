# epanet-inp-check

[![CI](https://github.com/ardilbarann/epanet-inp-check/actions/workflows/ci.yml/badge.svg)](https://github.com/ardilbarann/epanet-inp-check/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/epanet-inp-check.svg)](https://pypi.org/project/epanet-inp-check/)
[![Python versions](https://img.shields.io/pypi/pyversions/epanet-inp-check.svg)](https://pypi.org/project/epanet-inp-check/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/ardilbarann/epanet-inp-check/blob/main/LICENSE)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25108697.svg)](https://doi.org/10.5281/zenodo.25108697)

**Standalone, pure-Python static linter, EPANET 2.2 / 2.3 compatibility checker, and semantic `.inp` diff tool.**

- Zero C/native dependencies at runtime (single dependency: `pydantic>=2.0`, Python 3.12+).
- Deterministic bilingual diagnostics (English and Turkish: `--lang en|tr`).
- Exact 1-based line numbers and section locations across parse, topology, unit, dialect, and compatibility findings.
- Outputs to human-readable text, JSON, Markdown, and **SARIF 2.1.0** for GitHub Code Scanning.
- Semantic `.inp` diff (`inpcheck diff`) ignoring row order, whitespace, comments, and floating-point noise.

> **Özet (Türkçe):** `epanet-inp-check`, EPANET `.inp` su dağıtım şebekesi dosyaları için saf Python ile yazılmış bağımsız bir statik denetleyici, EPANET 2.2 / 2.3 uyumluluk kontrol aracı ve anlamsal fark (`diff`) aracıdır. Metin, JSON, Markdown ve SARIF 2.1.0 çıktılarıyla hem İngilizce hem Türkçe (`--lang tr`) rapor üretir.

> **Non-Affiliation Disclaimer:** `epanet-inp-check` is an independent open-source project and is **not** affiliated with, endorsed by, or sponsored by the United States Environmental Protection Agency (US EPA) or Open Water Analytics (OWA). EPANET is developed by US EPA and maintained in open source by Open Water Analytics.

---

## Installation

```bash
pip install epanet-inp-check
```

For development and optional live EPANET 2.2 differential testing (via `wntr`):

```bash
pip install -e ".[dev,engine]"
```

---

## Quick Start (CLI: `inpcheck`)

```bash
# Check an INP file against EPANET 2.2 rules (shorthand defaults to `check`)
inpcheck network.inp

# Check with Turkish diagnostics, targeting EPANET 2.3 migration rules
inpcheck check network.inp --target 2.3 --lang tr

# Emit SARIF 2.1.0 for CI / GitHub Code Scanning, failing on warnings or errors
inpcheck check network.inp --format sarif --fail-on warning > results.sarif

# Semantic diff ignoring comments, row ordering, and float noise within 1e-6
inpcheck diff baseline.inp proposed.inp --float-tol 1e-6 --format markdown
```

### Exit Codes

| Code | Meaning |
| ---: | --- |
| `0` | Clean (no findings at or above `--fail-on`, or diff completed) |
| `1` | Findings at or above `--fail-on` (or semantic differences with `diff --exit-code`) |
| `2` | Unreadable file, undecodable encoding, or CLI usage error |

---

## Quick Start (Python API)

```python
from epanet_inp_check import check_file, check_text, diff_files, to_sarif

report = check_file("network.inp", target="2.2")
print(report.flow_units, report.flow_units_source, report.summary())
for finding in report.findings:
    print(f"L{finding.line_no} [{finding.severity}] {finding.code}: {finding.message('en')}")

sarif_doc = to_sarif(report)

diff = diff_files("old.inp", "new.inp", float_tol=1e-6, ignore_zero_demands=True)
print(diff.is_equivalent, diff.node_count_delta, diff.total_base_demand_delta)
```

---

## Measured EPANET 2.2 Engine Facts vs. Static 2.3 Rules

All EPANET 2.2 token, quoting, line-break, and silent-acceptance behaviours encoded in this checker were measured directly against **`wntr 1.5.0` bundled `libepanet2` (`EN_getversion == 20200`, EPANET 2.2.0)** and are re-verified by `tests/test_engine_differential.py`:

| Behaviour | Measured EPANET 2.2.0 Result | Checker Diagnostic |
| --- | --- | --- |
| `UNITS SI` / `UNITS SIX` | Accepted (`rc=0`), solved as `LPS` (`flow_units=5`); `UNITS S` rejected (`rc=200`) | Resolved as `LPS` + `W_UNITS_SI_ALIAS` |
| Embedded CR (`Units\rLPS`) | LF-only line split; `\r` is an in-line separator (`rc=0`, `LPS`), while `splitlines()` splits it | Parsed as `LPS` + `W_LINE_BREAK_DISCREPANCY` |
| Embedded VT/FF (`Units\x0bLPS`) | Not a token separator in EPANET (`rc=0`, stays `GPM`), whereas Python splits on it | Parsed as 1 token (stays `GPM`) + `W_LINE_BREAK_DISCREPANCY` + `E_UNWRITABLE_TEXT` |
| Quoted header in `[COORDINATES]` / `[VERTICES]` (`"[OPTIONS]"`) | Treated as a live section header (`rc=0`, shifts active section and units) | `E_QUOTED_SECTION_HEADER` |
| Two-token multi-word options (`Demand 1.51`, `Specific 0.8`, `Emitter 0.7`, `Minimum 5`, `Required 20`, `Pressure Exponent`, `Hydraulics Save`) | Accepted silently (`rc=0`) without applying any value (value must be in column 3) | `W_INP_LINE_NOT_APPLIED` |
| `[OPTIONS] PRESSURE` unit rules | Ignored under US flow units (always `psi`); under SI, `PRESSURE PSI` coerced to metres (`m`), only `PRESSURE KPA` yields `kPa` | `W_PRESSURE_OPTION_IGNORED` / `I_PRESSURE_OPTION_NOT_EFFECTIVE` |
| EPANET 3 dialect keywords (`FLOW_UNITS`, `DEMAND_MULTIPLIER`, `TOTAL_DURATION`, …) | Refused (`rc=200`) or prefix-matched without applying value (`rc=0`) | `E_INP_LINE_REFUSED` / `W_INP_LINE_NOT_APPLIED` + `E_INP_DIALECT` / `W_INP_DIALECT` |
| `[DEMANDS]` rows vs `[JUNCTIONS]` column & `MULT*` keyword | `[DEMANDS]` rows replace junction column; any `MULT*` first token sets global multiplier | `W_DEMAND_DOUBLE_DEFINITION` / `W_DEMANDS_MULTIPLY_KEYWORD` |
| Cross-type duplicate node/link IDs, missing `[DEMANDS]`/`[STATUS]`/`GPV` refs, invalid `[TANKS]` overflow | Rejected by EPANET 2.2.0 (`rc=200`) | `E_DUPLICATE_ID`, `E_DEMAND_NODE_MISSING`, `E_STATUS_LINK_MISSING`, `E_STATUS_VALUE_INVALID`, `E_CURVE_MISSING`, `E_PARSE_ERROR` |
| 2.3-only syntax (`[LEAKAGE]`, `PCV`, `DISABLED` controls, `BACKFLOW ALLOWED NO`, `PRESSURE BAR`/`FEET`) | Rejected by EPANET 2.2.0 (`rc=200`) | `E_COMPAT_23_FEATURE` (under `--target 2.2`) |
| Non-positive pipe roughness (`0`, `-5`) | Accepted at `EN_open` in EPANET 2.2.0 (`rc=0`) | `W_ROUGHNESS_RANGE` (`2.2`) / `E_COMPAT_23_NONPOSITIVE_ROUGHNESS` (`2.3`) |

> **Honest status of EPANET 2.3 checks:** Target `--target 2.3` migration rules (`W_COMPAT_23_DEPRECATED`, `E_COMPAT_23_NONPOSITIVE_ROUGHNESS`, `E_COMPAT_23_COMMA_DECIMAL`, `E_SELF_LOOP`) and acceptance of 2.3 syntax (`[LEAKAGE]`, `PCV`, `BACKFLOW ALLOWED`, `PRESSURE BAR`/`FEET`, `DISABLED`) are verified live in the `epanet-23-differential` Ubuntu GitHub Actions job (`tests/test_engine_epanet23.py` against `owa-epanet>=2.3.5`). Because `owa-epanet` does not currently publish macOS ARM64 Python 3.12 wheels, `tests/test_engine_epanet23.py` skips cleanly locally on macOS ARM64 and runs live in Ubuntu CI.

---

## GitHub Actions (SARIF Code Scanning)

```yaml
name: EPANET INP Check
on: [push, pull_request]

jobs:
  inp-check:
    runs-on: ubuntu-latest
    permissions:
      security-events: write
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: pip install epanet-inp-check
      - name: Run inpcheck
        run: inpcheck check models/*.inp --target 2.2 --format sarif > epanet.sarif
        continue-on-error: true
      - name: Upload SARIF
        uses: github/codeql-action/upload-sarif@v3
        with:
          sarif_file: epanet.sarif
```

---

## Related Tools

`epanet-inp-check` complements the existing EPANET open-source ecosystem rather than replacing hydraulic solvers or GIS workbenches:

- **[OWA-EPANET](https://github.com/OpenWaterAnalytics/EPANET)** — the reference C hydraulic and water-quality engine (2.2 / 2.3).
- **[WNTR](https://github.com/USEPA/WNTR)** — Python library for water network resilience modelling, simulation, and INP I/O.
- **[epanet-js (Network Review)](https://epanetjs.com/)** — browser-based hydraulic modeller with interactive topology and data review checks.
- **[QGISRed](https://qgisred.upv.es/)** — QGIS plugin for building, editing, and validating EPANET networks in GIS.
- **[Vitens/epanet-rs](https://github.com/Vitens/epanet-rs)** — Rust bindings and tooling for EPANET.

---

## Citation

If you use `epanet-inp-check` in research, teaching, or engineering workflows, please cite it via Zenodo DOI [10.5281/zenodo.25108697](https://doi.org/10.5281/zenodo.25108697) or [CITATION.cff](CITATION.cff) (GitHub's "Cite this repository" panel).

---

## License

MIT License. See [LICENSE](LICENSE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
