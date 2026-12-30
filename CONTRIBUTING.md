# Contributing to VacAgent

Use Python 3.11+ on Linux or macOS. From the repository root, create a development environment.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]' build
python -m pytest -q
ruff check vacagent tests scripts
ruff format --check vacagent tests scripts
```

The default suite uses synthetic files in temporary directories, simulated decisions and
mock HTTP responses. It needs no model, token or personal configuration. Keep new tests
isolated. Never run a sort against the checkout or a real user's files as a test.

An optional integration test, `python -m pytest -q tests/live_lmstudio.py`, uses the
configured local text and vision models. It builds a synthetic invoice and declines the
proposed move. Run it explicitly after configuring LM Studio.

## Where to make changes

- `vacagent/cli.py` and `terminal.py` handle arguments, progress and approval prompts.
- `vacagent/engine/graph.py` runs the LangGraph workflow. `planner.py` traverses directories
  and validates proposed actions. `state.py` defines the run and item records.
- `extract.py`, `vision.py` and `render.py` read files. `model.py` prepares local model
  requests and validates structured responses. `tools.py` handles filesystem operations.
- `journal.py` and `report.py` write local run data. Keep raw model responses, images and
  document excerpts out of persistent output.

## Check a release

Build in a clean checkout. Use a fresh output directory to avoid mixing releases.

```bash
python -m build
python scripts/check_release.py dist
```

The check inspects the wheel and source archive for unexpected files and common markers
of private configuration. It only detects a subset of possible secrets. Review
`git diff --cached` before publishing. Use synthetic examples in issues and pull requests,
and follow [SECURITY.md](SECURITY.md) for private reports.
