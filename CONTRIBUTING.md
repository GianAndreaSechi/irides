# Contributing to Irides

Thanks for looking at Irides. It's a small open-source project (Apache-2.0),
mostly maintained by one person, so feedback, bug reports and small,
well-scoped pull requests are all genuinely welcome.

## What Irides is

Irides documents database schemas and maps database tables to the code that
uses them. The repository is a monorepo with four Python packages:

- `packages/core` — `irides-core`: database introspection and shared models
- `packages/cli` — `irides-cli`: the command-line interface
- `packages/prism` — `irides-prism`: repository scanner that generates
  versioned `database.md` / `technology.md` overviews
- `packages/enrichment` — `irides-enrichment`: links tables to code

Tests live in `tests/`, mirroring the packages (`tests/prism`, `tests/core`,
and so on).

## Reporting a problem

The most useful bug report includes:

- what you ran (command and package versions),
- what you expected and what happened instead,
- if detection missed or misread a table: a minimal code snippet or fixture
  showing the pattern (entity, mapping file, query), with names anonymised
  if needed.

A missed table with a reproducible snippet is a great contribution on its
own — detection gaps are exactly what this project needs to hear about.

## Development setup

Requires Python 3.11 or newer.

```bash
git clone https://github.com/GianAndreaSechi/irides.git
cd irides
python -m venv .venv
source .venv/bin/activate
pip install -e "packages/core[dev]"
pip install -e "packages/prism[dev]"
pytest tests/prism
```

Install only the packages you are working on; `irides-prism` depends on
`irides-core`, so install core first when working on Prism.

## Making a change

- Open an issue first for anything larger than a small fix, so we can agree
  on the approach before you spend time on it.
- Keep pull requests small and focused: one detector, one fix, one feature.
- Add or update tests. For detection work, a fixture that reproduces the
  pattern plus a test asserting the detected table is the expected shape —
  see the existing tests in `tests/prism` (for example
  `test_php_detection.py` and `test_js_detection.py`).
- Run the relevant test folder before opening the PR, e.g.
  `pytest tests/prism`.
- If your change affects what Irides can or cannot detect, say so plainly in
  the PR description. Irides tries to declare its doubts instead of
  producing clean-looking but incomplete output; contributions should keep
  that spirit.

## Good first contributions

- A detector (or fixture) for an ORM or mapping style Irides misses today.
- A minimal reproduction for a table name pattern that goes undetected.
- Documentation fixes: unclear README sections, missing examples.

Look for issues labelled `good first issue`, or open one describing what
you'd like to try.

## Licence

By contributing, you agree that your contributions are licensed under the
Apache License 2.0, the same licence as the project.
