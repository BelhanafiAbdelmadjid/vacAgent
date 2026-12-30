# VacAgent

**Review and organize files with a local AI model.** VacAgent reads documents and images,
suggests where each item belongs, and explains each proposed move before you approve it.
It runs in your terminal with LangGraph and an existing LM Studio server.

[Guide en français](docs/guide.fr.md) · [Privacy and safety](SECURITY.md) · [Contributing](CONTRIBUTING.md)

| Command | What it does |
| --- | --- |
| `clean` | Keeps files where they belong, routes them to known folders, or sets them aside for review. |
| `organize` | Groups items inside the selected directory and proposes new folders when useful. |

Both commands default to **interactive approval**. VacAgent never permanently deletes files.
The CLI, model explanations and HTML report are currently in French. You can answer the
approval prompts in English.

## Install

Use Python 3.11 or newer on macOS or Linux, Git, and either [uv](https://docs.astral.sh/uv/)
or [pipx](https://pipx.pypa.io/). Install directly from this repository.

```bash
uv tool install git+https://github.com/BelhanafiAbdelmadjid/vacAgent.git
vacagent --version
```

With pipx, run `pipx install git+https://github.com/BelhanafiAbdelmadjid/vacAgent.git`.
From a local checkout, run `uv tool install .`. For a development environment, see
[CONTRIBUTING.md](CONTRIBUTING.md).

## Connect your local model

1. In LM Studio, use a local text model such as DeepSeek with structured JSON output.
   A vision model is optional for images, scans and embedded graphics.
2. Run `curl -fsS http://127.0.0.1:1234/v1/models` to see the available model IDs, or copy
   them from the server panel. Use your server's port if it differs.
3. Replace the example ID below with an exact `id` from your server. To enable vision,
   append `--vision-model 'your-vision-model-id'` on this first run.

```bash
vacagent init --model 'your-local-model-id'
```

This creates private `~/.vacagent/.env` and `~/.vacagent/conf.json` files. Running `init` again
only creates missing files. To change a model later, edit your `.env`. VacAgent connects to
your existing server and never launches LM Studio.

## Try it on a sample

```bash
sample="$(mktemp -d)"
printf 'Invoice for a replacement bicycle wheel. Paid in full.\n' > "$sample/receipt.txt"
printf 'Packing list for a weekend camping trip.\n' > "$sample/trip.txt"
vacagent organize "$sample" --files-only --ui
```

Watch the current step, item and progress in the terminal or local browser view.
After analysis, approve each proposed change with `y` or `o`, or press Enter to decline.
Review and approval happen in the terminal. The browser view becomes the final report.

### Give clean a place to send files

Edit `~/.vacagent/conf.json` to describe **existing** folders. Use absolute paths or
paths starting with `~/`. Descriptions provide context. Each move still needs a reason.

```json
{
  "~/Documents/Invoices": "Receipts, invoices and proof of payment",
  "~/Documents/Trips": "Itineraries, packing lists and travel reservations"
}
```

The default is an empty object, so no external filing destinations are enabled.
`clean` creates a review folder inside the selected directory at startup, even in approval
mode. Its default name is `.vacagent-review`. Inspect it yourself before discarding anything.

## Usage

```bash
# With no path, the current directory is selected
vacagent clean --execution approve

# Read individual files through level 2, ignoring root-level folder memory
vacagent clean "$sample" --files-only --subdirs --max-depth 2 --no-root-memory

# Review every unclassified item, including unsupported files
vacagent clean "$sample" --must-act --execution approve --ui

# Organize nested files with approval
vacagent organize "$sample" --subdirs --files-only

# Apply validated changes immediately, without a prompt
vacagent organize "$sample" --execution auto
vacagent clean "$sample" --execution auto
```

| Option | Behavior |
| --- | --- |
| `--execution approve` | Default. Review each move and folder creation. EOF or Ctrl+C during review cancels the entire pending plan. |
| `--execution auto` | Applies valid changes without confirmation. Completed changes have no automatic rollback. |
| `--files-only` | Keeps existing directories in place. Otherwise, a directory move includes **all** its descendants, even beyond the depth limit. |
| `--subdirs` | Descends without a depth limit. By default only direct entries are inspected. |
| `--max-depth N` | Requires `--subdirs`. Root is level 0. Level 1 includes the contents of direct subdirectories. |
| `--no-root-memory` | Disables context memory at the root. Subdirectories retain independent, temporary memory. |
| `--must-act` | Only for `clean`. Sends unclassified items to review, including unreadable, unsupported and potentially sensitive files. With `auto`, these moves need no confirmation. |
| `--ui` | Opens the self-refreshing local HTML report. Approval remains in the terminal. |

### Configuration

Shell variables take precedence over [the configuration file](.env.example). Export
`VACAGENT_HOME` **in your shell** before running `init` to use a different absolute directory.
An existing editable checkout with its own `.env` still uses its adjacent `conf.json` unless
`VACAGENT_HOME` is set. The directory being sorted is never searched for settings.

| Variable | Default or purpose |
| --- | --- |
| `LM_STUDIO_BASE_URL` | `http://127.0.0.1:1234/v1`. Only loopback addresses are accepted. |
| `LM_STUDIO_MODEL` | Required local model ID. |
| `LM_STUDIO_VISION_MODEL` | Optional local vision model ID. |
| `LM_STUDIO_API_KEY` | Empty unless your local server requires authentication. |
| `LM_STUDIO_MAX_TOKENS` | Initial response limit, 2,048 tokens. Valid range is 256–16,384. |
| `VACAGENT_REVIEW_DIR` | Single folder name, default `.vacagent-review`. |
| `VACAGENT_CONF` | Optional absolute path to the known folder JSON file. |
| `VACAGENT_RUNS_DIR` | Optional absolute directory for run logs and reports, default `~/.vacagent/runs`. |

## What gets read and stored

VacAgent extracts text from UTF-8, BOM-marked UTF-16, PDF, DOCX and OpenDocument files.
A vision model can inspect still images, scans and supported embedded images. Current limits
include 24 MiB per file, 96,000 extracted characters, 60 PDF pages and 24 visuals per file.
It reports incomplete readings and unsupported formats. Uncertainty normally leaves an item
in place. A model can still make a confident mistake.

The client sends file names, extracted content, visual previews and relevant folder descriptions
to **your local LM Studio server**. These can contain personal data. Absolute destination paths
are represented by IDs in `clean` and relative paths in `organize`. There is no cloud fallback.

Each run saves `actions.jsonl` and `rapport.html` in a private run directory. Both include local
paths, reasons, approvals and outcomes. Keep them private. See [SECURITY.md](SECURITY.md) for
limitations, including whole-folder moves, collision handling and local model logs.
