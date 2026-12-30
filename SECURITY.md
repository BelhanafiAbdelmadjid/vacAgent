# Privacy and safe use

## Before running a sort

Start on a copy or use a temporary directory. Review each proposed destination,
especially for sensitive documents. A wrong classification can move information to a
folder with different access permissions or cloud sync enabled.

- Keep `--execution approve` for unfamiliar data. `clean` prepares its review folder
  before prompting. The other actions run after the review is complete.
- Use `--files-only` for individual decisions. A whole-directory move carries every
  descendant, including files the model never saw.
- Use `--must-act` deliberately. Files that cannot be read or confidently classified
  can still go to the review folder. This includes some files excluded from model input.
- Keep your settings, run directories and source checkout outside folders you sort.
  Avoid concurrent edits. Retain backups and check the report before clearing the review folder.

## What stays on the machine

The model client accepts only `127.0.0.1`, `localhost` and `[::1]` with a `/v1` API base.
HTTP redirects, environment proxies and LangGraph tracing are disabled during inference.
VacAgent has no remote inference fallback. Use a trusted local server and check its own
logging, network access and model configuration. A service listening locally can still
forward or retain requests independently of VacAgent.

The local model may receive file names, document text, rendered images, configured
folder descriptions and recent folder decisions. It can receive personal information.
Filtering of key files and common credential patterns is best effort. It cannot reliably
redact all secrets, especially those printed in images. Descriptions and file contents
are untrusted input. Model output is a proposal and must pass engine checks.

VacAgent discards folder memory when that folder is complete. It stores paths, decisions,
short reasons, approvals and outcomes in `actions.jsonl` and `rapport.html`. Reasons can
themselves reveal sensitive details. Protect these files and delete old reports when
you no longer need them. Keep `.env`, `conf.json` and local run data out of Git.

## Filesystem boundaries

`organize` restricts destinations to the selected root. `clean` can also use directories
explicitly listed in your configuration. Symlinks and special files are skipped as
individual entries. Moves use exclusive renames on supported macOS and Linux filesystems.
A conflict during execution, a cross-device move or missing platform support causes an
error. There is no copy-and-delete fallback or automatic undo. For a mistaken move, use
the recorded source and destination to restore the file manually.

## Reporting a concern

Use GitHub's private vulnerability reporting option if enabled, or contact the maintainer
privately. Include the version, platform and minimal steps using invented data. Never
attach real documents, configuration, tokens, full paths or unredacted run reports.
