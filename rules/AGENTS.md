# Persistent Cross-Session Memory (Neo claude-mem)

This workspace uses **Neo claude-mem** for persistent, local SQLite FTS5 memory across sessions.

## Using Injected Memory

- At session start, a compact index of relevant memories and recent session summaries for this workspace may be injected automatically.
- Treat injected memories as historical context: verify current file state before acting on older facts, and avoid re-solving already documented issues or repeating failed approaches.
- When you need deeper details about a prior session, decision, or bugfix, activate the `neo-mem` skill and follow progressive lookup: `search` (compact index) -> `timeline` (chronological context) -> `get` (full details for selected IDs only).

## Recording High-Value Knowledge

Routine file edits and commands are captured automatically, but you should explicitly save durable high-signal knowledge via `mem_cli.py save`:

- **Architecture & design decisions** (`--tag architecture` or `--tag decision`, importance `8`-`9`): why a library, schema, or pattern was chosen and what trade-offs were accepted.
- **Non-obvious bugfixes** (`--tag bugfix`, importance `7`-`8`): root cause, subtle environment quirk, and the exact fix.
- **User preferences & conventions** (`--tag preference`, importance `7`-`8`): coding style, tooling, naming, or workflow rules the user states.
- **Key project commands** (`--tag command`, importance `6`-`7`): verified build, migration, or test commands with required flags.

## Hygiene & Privacy

- Keep saved titles short and searchable; keep content concise and factual.
- Never save secrets, tokens, passwords, private keys, or personal credentials in explicit memory saves. Wrap sensitive snippets in `<private>...</private>` if you want automatic capture to strip them.
