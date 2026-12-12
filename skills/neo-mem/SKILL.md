---
name: neo-mem
description: >-
  Search, save, inspect chronological timelines, and manage persistent
  cross-session project memories stored in Neo claude-mem's local SQLite FTS5
  database. Use when the user asks about previous sessions ("did we already
  solve this?", "what did we decide last time?", "show project memory"), when
  checking historical context before making changes, or when recording major
  architectural decisions, bugfixes, and preferences.
---

# Neo claude-mem (`neo-mem`)

Manage persistent, cross-session memory for the current workspace (or globally across workspaces) using the zero-dependency Python CLI bundled with this plugin.

The CLI script lives at [scripts/mem_cli.py](../../scripts/mem_cli.py) relative to this `SKILL.md` file (i.e. `<plugin_dir>/scripts/mem_cli.py`). Replace `<MEM_CLI>` below with its absolute path when invoking `run_command`.

## Token-Efficient 3-Step Recall Workflow

Always use progressive disclosure when recalling past work so you do not flood context:

### 1. Search (Compact Index)

Find relevant memories by keywords using SQLite FTS5 full-text search:

```bash
python "<MEM_CLI>" search "auth token refresh" --workspace "<WORKSPACE_PATH>" --limit 15
```

- Returns compact index rows (`#ID`, date, tag, importance, title) so you can scan cheaply.
- Add `--all` to search across all workspaces instead of only the current one.
- Filter by `--tag decision|bugfix|architecture|preference|command|feature|discovery|session` or `--kind memory|observation|summary`.

### 2. Timeline (Chronological Context)

Inspect what happened right before and after an interesting memory `#ID` (or automatically anchor on a query):

```bash
python "<MEM_CLI>" timeline --anchor 42 --before 4 --after 4 --workspace "<WORKSPACE_PATH>"
python "<MEM_CLI>" timeline --query "database migration" --before 3 --after 3 --workspace "<WORKSPACE_PATH>"
```

### 3. Get Full Details (Filtered IDs Only)

Fetch complete content and affected file paths only for the specific IDs you actually need:

```bash
python "<MEM_CLI>" get 42 45 48
```

## Saving Important Memories

Explicitly save durable decisions, root-cause bugfixes, user preferences, or verified project commands:

```bash
python "<MEM_CLI>" save \
  --workspace "<WORKSPACE_PATH>" \
  --tag architecture \
  --importance 8 \
  --title "Use SQLite WAL mode for local persistence" \
  --content "Chose WAL + busy_timeout=5000 so concurrent hook and CLI calls never fail with database locked errors." \
  --files "scripts/mem_store.py"
```

### Recommended Tags & Importance Levels

| Tag | When to use | Suggested importance |
| :--- | :--- | :--- |
| `architecture` | Core design choices, schemas, module boundaries | `8`–`9` |
| `decision` | Trade-offs, chosen approaches, rejected alternatives | `8`–`9` |
| `bugfix` | Root cause and fix for non-obvious bugs | `7`–`8` |
| `preference` | User style, workflow, or tooling preferences | `7`–`8` |
| `command` | Verified build, test, deploy, or migration commands | `6`–`7` |
| `feature` | Notable implemented capabilities | `6`–`7` |
| `discovery` | Codebase facts, hidden constraints, gotchas | `6`–`7` |

## Other Useful Commands

- **Recent memories**:
  `python "<MEM_CLI>" recent --workspace "<WORKSPACE_PATH>" --limit 15`
- **Database statistics**:
  `python "<MEM_CLI>" stats --workspace "<WORKSPACE_PATH>"`
- **Delete outdated or wrong memories**:
  `python "<MEM_CLI>" delete 12 13`
- **Export / backup to JSON**:
  `python "<MEM_CLI>" export --workspace "<WORKSPACE_PATH>" --output memories-backup.json`
- **Import from JSON**:
  `python "<MEM_CLI>" import memories-backup.json`
- **Prune low-importance noise and duplicates**:
  `python "<MEM_CLI>" prune --workspace "<WORKSPACE_PATH>" --days 30 --max-importance 3`

Add `--json` to `search`, `get`, `recent`, `timeline`, `save`, `delete`, `stats`, or `prune` whenever structured JSON output is easier to parse.

## Privacy & Storage Location

- By default, the database is stored in `$PLUGIN_DATA/memory.db` (fallback: `~/.gemini/config/plugin-data/neo-claude-mem/memory.db`), or the path set in `NEO_MEM_DB`.
- Never explicitly save API keys, passwords, tokens, or secrets. Automatic hook capture strips `<private>...</private>` blocks and redacts common secret patterns.
