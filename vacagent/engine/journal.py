import json
import os
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from .state import Item, Options, RunState
from .tools import directory_fd


def new_run(options: Options, runs_dir: Path) -> RunState:
    now = datetime.now(UTC)
    run_id = f"{now:%Y%m%dT%H%M%SZ}-{uuid4().hex}"
    output = runs_dir / run_id
    with directory_fd(runs_dir, create_parents=True) as fd:
        os.mkdir(run_id, mode=0o700, dir_fd=fd)
    return RunState(
        options=options,
        run_id=run_id,
        started_at=now.isoformat(),
        log_path=output / "actions.jsonl",
        report_path=output / "rapport.html",
        items=[],
        interrupted=False,
    )


def log(state: RunState, event: str, item: Item | None = None, **details):
    options = state["options"]
    row = {
        "run_id": state["run_id"],
        "timestamp": datetime.now(UTC).isoformat(),
        "event": event,
        "mode": options.mode,
        "execution": options.execution,
        "must_act": options.must_act,
        "root": options.root,
    }
    if item is not None:
        row.update({k: v for k, v in asdict(item).items() if k not in ("stamp", "target_id")})
        row["approval_required"] = item.validation != "not_required"
        if item.action in ("move", "review"):
            row["source"] = item.path
    elif event == "start":
        row.update(asdict(options))
    elif event == "end":
        row.update(interrupted=state["interrupted"], report=state["report_path"])
    row.update(details)
    with state["log_path"].open("a", encoding="utf-8", errors="backslashreplace") as stream:
        stream.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")


def record(state: RunState, item: Item):
    state["items"].append(item)
    log(state, "analysis" if item.action != "mkdir" else "directory", item)
