# Contributing to `epanet-inp-check`

Thank you for your interest in contributing!

## License & Developer Certificate of Origin (DCO)

All contributions to `epanet-inp-check` are accepted under the **MIT License**
(see `LICENSE`).

Every commit must include a Developer Certificate of Origin (DCO 1.1) sign-off
line in the commit message (`git commit -s`):

```text
Signed-off-by: Your Name <your.email@example.com>
```

By signing off, you certify that you have the right to submit the contribution
under the project's MIT License in accordance with the DCO 1.1
(https://developercertificate.org/).

## Development Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,engine]"
```

## Quality Checks

Run linting, static type checking, pure-Python unit/property tests, and live
EPANET 2.2 engine-differential tests before opening a pull request:

```bash
ruff check src tests
mypy src
pytest -m "not engine"
pytest -m engine
```

## Rules for Hydraulic Behaviour Claims

1. Any claim about how EPANET 2.2 parses or evaluates a token, line break, or
   option must be pinned by an automated engine-differential test in
   `tests/test_engine_differential.py`.
2. Every diagnostic finding must provide clear, accurate messages in both
   English (`message_en`) and Turkish (`message_tr`).
3. Do not commit proprietary utility models or third-party benchmark `.inp`
   files; write minimal synthetic fixtures instead.
