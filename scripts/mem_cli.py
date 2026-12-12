#!/usr/bin/env python3
"""
Neo claude-mem CLI — Query, save, inspect timelines, and manage persistent memories.

Zero external dependencies (Python 3 stdlib + SQLite FTS5).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

# Ensure sibling mem_store.py is importable regardless of CWD or PYTHONPATH.
_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from mem_store import VALID_KINDS, VALID_TAGS, MemoryStore  # noqa: E402


def _configure_stdio() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def _format_compact_table(items: list[dict[str, Any]], *, anchor_id: int | None = None) -> str:
    if not items:
        return "No memories found."
    lines = ["| ID | Date | Kind | Tag | Imp | Title |", "|---|---|---|---|---|---|"]
    for item in items:
        marker = ">> " if anchor_id is not None and item["id"] == anchor_id else ""
        date_s = (item.get("created_at") or "")[:10]
        title = str(item.get("title") or "").replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| {marker}#{item['id']} | {date_s} | {item['kind']} | {item['tag']} | "
            f"p{item['importance']} | {title} |"
        )
    return "\n".join(lines)


def _format_full_records(items: list[dict[str, Any]]) -> str:
    if not items:
        return "No memories found."
    blocks: list[str] = []
    for item in items:
        header = (
            f"### #{item['id']} [{item['kind']}/{item['tag']}|p{item['importance']}] "
            f"{item['title']}"
        )
        meta = (
            f"Workspace: {item['workspace_name']} ({item['workspace']}) | "
            f"Created: {item['created_at']} | Updated: {item['updated_at']}"
        )
        parts = [header, meta]
        if item.get("conversation_id"):
            parts.append(f"Conversation: {item['conversation_id']}")
        if item.get("files"):
            parts.append(f"Files: {', '.join(item['files'])}")
        parts.append("")
        parts.append(str(item.get("content") or ""))
        blocks.append("\n".join(parts))
    return "\n\n---\n\n".join(blocks)


def _resolve_ws_arg(workspace: str | None, all_workspaces: bool) -> str | None:
    if all_workspaces:
        return None
    if workspace:
        return workspace
    return os.getcwd()


def cmd_search(store: MemoryStore, args: argparse.Namespace) -> int:
    query = " ".join(args.query).strip()
    ws = _resolve_ws_arg(args.workspace, args.all)
    results = store.search(
        query,
        workspace=ws,
        include_global=not args.no_global,
        tag=args.tag,
        kind=args.kind,
        min_importance=args.min_importance,
        limit=args.limit,
    )
    if args.json:
        _print_json({"query": query, "count": len(results), "results": results})
    elif args.full:
        print(_format_full_records(results))
    else:
        print(_format_compact_table(results))
    return 0


def cmd_get(store: MemoryStore, args: argparse.Namespace) -> int:
    results = store.get(args.ids)
    if args.json:
        _print_json({"count": len(results), "results": results})
    else:
        print(_format_full_records(results))
    return 0


def cmd_save(store: MemoryStore, args: argparse.Namespace) -> int:
    content = args.content if args.content is not None else args.text
    if not content:
        if not sys.stdin.isatty():
            content = sys.stdin.read().strip()
        if not content:
            print("Error: --content (or stdin) is required.", file=sys.stderr)
            return 2

    files: list[str] = []
    if args.files:
        for chunk in args.files:
            files.extend(p.strip() for p in chunk.split(",") if p.strip())

    ws = "global" if args.global_scope else (args.workspace or os.getcwd())
    record = store.save(
        workspace=ws,
        title=args.title,
        content=content,
        tag=args.tag,
        importance=args.importance,
        kind=args.kind,
        conversation_id=args.conversation_id or "",
        files=files,
        redact_secrets=args.redact_secrets,
    )
    if args.json:
        _print_json(record)
    else:
        status = "Updated existing duplicate" if record.get("deduplicated") else "Saved"
        print(
            f"{status} memory #{record['id']} [{record['tag']}|p{record['importance']}] "
            f"in {record['workspace_name']}: {record['title']}"
        )
    return 0


def cmd_recent(store: MemoryStore, args: argparse.Namespace) -> int:
    ws = _resolve_ws_arg(args.workspace, args.all)
    results = store.recent(
        workspace=ws,
        include_global=not args.no_global,
        tag=args.tag,
        kind=args.kind,
        min_importance=args.min_importance,
        limit=args.limit,
    )
    if args.json:
        _print_json({"count": len(results), "results": results})
    elif args.full:
        print(_format_full_records(results))
    else:
        print(_format_compact_table(results))
    return 0


def cmd_timeline(store: MemoryStore, args: argparse.Namespace) -> int:
    ws = None if args.all else (args.workspace or os.getcwd())
    data = store.timeline(
        anchor_id=args.anchor,
        query=args.query,
        workspace=ws if args.anchor is None else None,
        before=args.before,
        after=args.after,
    )
    if args.json:
        _print_json(data)
    elif args.full:
        print(_format_full_records(data["items"]))
    else:
        print(_format_compact_table(data["items"], anchor_id=data.get("anchor_id")))
    return 0


def cmd_delete(store: MemoryStore, args: argparse.Namespace) -> int:
    deleted = store.delete(args.ids)
    if args.json:
        _print_json({"deleted": deleted, "ids": args.ids})
    else:
        print(f"Deleted {deleted} memory record(s).")
    return 0


def cmd_stats(store: MemoryStore, args: argparse.Namespace) -> int:
    ws = args.workspace if args.workspace else None
    data = store.stats(workspace=ws)
    if args.json:
        _print_json(data)
    else:
        print(f"Database : {data['db_path']} ({data['db_size_bytes']} bytes)")
        print(f"FTS5     : {'enabled' if data['fts5_enabled'] else 'fallback-like'}")
        print(f"Total    : {data['total']} memories")
        if data["oldest"]:
            print(f"Range    : {data['oldest']} -> {data['newest']}")
        if data["by_kind"]:
            kinds_s = ", ".join(f"{k}={v}" for k, v in data["by_kind"].items())
            print(f"By kind  : {kinds_s}")
        if data["by_tag"]:
            tags_s = ", ".join(f"{k}={v}" for k, v in data["by_tag"].items())
            print(f"By tag   : {tags_s}")
        if data["workspaces"]:
            print("Workspaces:")
            for w in data["workspaces"]:
                print(f"  - {w['name']} ({w['workspace']}): {w['count']}")
    return 0


def cmd_export(store: MemoryStore, args: argparse.Namespace) -> int:
    data = store.export_data(workspace=args.workspace)
    rendered = json.dumps(data, ensure_ascii=False, indent=2)
    if args.output:
        out_path = Path(args.output).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered + "\n", encoding="utf-8")
        print(f"Exported {data['count']} memories to {out_path}")
    else:
        print(rendered)
    return 0


def cmd_import(store: MemoryStore, args: argparse.Namespace) -> int:
    in_path = Path(args.file).expanduser()
    payload = json.loads(in_path.read_text(encoding="utf-8"))
    summary = store.import_data(payload, workspace_override=args.workspace)
    if args.json:
        _print_json(summary)
    else:
        print(
            f"Imported {summary['imported']} new memories "
            f"({summary['deduplicated']} duplicates updated/skipped)."
        )
    return 0


def cmd_prune(store: MemoryStore, args: argparse.Namespace) -> int:
    summary = store.prune(
        workspace=args.workspace,
        max_age_days=args.days,
        max_importance=args.max_importance,
        keep_latest=args.keep,
        dedup_only=args.dedup_only,
    )
    if args.json:
        _print_json(summary)
    else:
        print(
            f"Pruned {summary['total_deleted']} records "
            f"(duplicates={summary['deleted_duplicates']}, "
            f"old={summary['deleted_old']}, overflow={summary['deleted_overflow']})."
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mem_cli.py",
        description="Neo claude-mem: Persistent SQLite FTS5 cross-session memory CLI.",
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Override SQLite DB path (default: $NEO_MEM_DB, $PLUGIN_DATA/memory.db, or ~/.gemini/config/plugin-data/neo-claude-mem/memory.db).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # search
    p_search = sub.add_parser("search", help="Search memories with SQLite FTS5.")
    p_search.add_argument("query", nargs="+", help="Search terms.")
    p_search.add_argument("--workspace", "-w", default=None, help="Workspace path (default: CWD).")
    p_search.add_argument("--all", "-a", action="store_true", help="Search across all workspaces.")
    p_search.add_argument("--no-global", action="store_true", help="Exclude global memories.")
    p_search.add_argument("--tag", choices=VALID_TAGS, default=None, help="Filter by tag.")
    p_search.add_argument("--kind", choices=VALID_KINDS, default=None, help="Filter by kind.")
    p_search.add_argument("--min-importance", type=int, default=1, help="Minimum importance (1-10).")
    p_search.add_argument("--limit", "-n", type=int, default=20, help="Max results.")
    p_search.add_argument("--full", action="store_true", help="Print full record contents.")
    p_search.add_argument("--json", action="store_true", help="Output JSON.")
    p_search.set_defaults(func=cmd_search)

    # get
    p_get = sub.add_parser("get", help="Fetch full memory records by ID(s).")
    p_get.add_argument("ids", nargs="+", type=int, help="Memory ID(s).")
    p_get.add_argument("--json", action="store_true", help="Output JSON.")
    p_get.set_defaults(func=cmd_get)

    # save
    p_save = sub.add_parser("save", help="Save a persistent memory explicitly.")
    p_save.add_argument("--title", "-t", required=True, help="Short searchable title.")
    p_save.add_argument("--content", "-c", default=None, help="Detailed memory content.")
    p_save.add_argument("--text", default=None, help="Alias for --content.")
    p_save.add_argument("--tag", choices=VALID_TAGS, default="decision", help="Memory tag.")
    p_save.add_argument("--importance", "-i", type=int, default=7, help="Importance score (1-10).")
    p_save.add_argument("--kind", choices=VALID_KINDS, default="memory", help="Record kind.")
    p_save.add_argument("--workspace", "-w", default=None, help="Workspace path (default: CWD).")
    p_save.add_argument("--global", dest="global_scope", action="store_true", help="Save as global memory.")
    p_save.add_argument("--files", action="append", default=None, help="Related file path(s), comma-separated or repeatable.")
    p_save.add_argument("--conversation-id", default="", help="Optional conversation ID.")
    p_save.add_argument("--redact-secrets", action="store_true", help="Also apply automatic secret redaction.")
    p_save.add_argument("--json", action="store_true", help="Output JSON.")
    p_save.set_defaults(func=cmd_save)

    # recent
    p_recent = sub.add_parser("recent", help="List recent memories.")
    p_recent.add_argument("--workspace", "-w", default=None, help="Workspace path (default: CWD).")
    p_recent.add_argument("--all", "-a", action="store_true", help="List across all workspaces.")
    p_recent.add_argument("--no-global", action="store_true", help="Exclude global memories.")
    p_recent.add_argument("--tag", choices=VALID_TAGS, default=None, help="Filter by tag.")
    p_recent.add_argument("--kind", choices=VALID_KINDS, default=None, help="Filter by kind.")
    p_recent.add_argument("--min-importance", type=int, default=1, help="Minimum importance (1-10).")
    p_recent.add_argument("--limit", "-n", type=int, default=15, help="Max results.")
    p_recent.add_argument("--full", action="store_true", help="Print full record contents.")
    p_recent.add_argument("--json", action="store_true", help="Output JSON.")
    p_recent.set_defaults(func=cmd_recent)

    # timeline
    p_tl = sub.add_parser("timeline", help="Show chronological context around an anchor ID or query.")
    p_tl.add_argument("--anchor", type=int, default=None, help="Anchor memory ID.")
    p_tl.add_argument("--query", "-q", default=None, help="Find anchor from search query.")
    p_tl.add_argument("--workspace", "-w", default=None, help="Workspace path (default: CWD).")
    p_tl.add_argument("--all", "-a", action="store_true", help="Search all workspaces for anchor.")
    p_tl.add_argument("--before", type=int, default=5, help="Items before anchor.")
    p_tl.add_argument("--after", type=int, default=5, help="Items after anchor.")
    p_tl.add_argument("--full", action="store_true", help="Print full record contents.")
    p_tl.add_argument("--json", action="store_true", help="Output JSON.")
    p_tl.set_defaults(func=cmd_timeline)

    # delete
    p_del = sub.add_parser("delete", help="Delete one or more memories by ID.")
    p_del.add_argument("ids", nargs="+", type=int, help="Memory ID(s) to delete.")
    p_del.add_argument("--json", action="store_true", help="Output JSON.")
    p_del.set_defaults(func=cmd_delete)

    # stats
    p_stats = sub.add_parser("stats", help="Show memory database statistics.")
    p_stats.add_argument("--workspace", "-w", default=None, help="Filter stats to a workspace.")
    p_stats.add_argument("--json", action="store_true", help="Output JSON.")
    p_stats.set_defaults(func=cmd_stats)

    # export
    p_exp = sub.add_parser("export", help="Export memories to JSON.")
    p_exp.add_argument("--workspace", "-w", default=None, help="Filter export to a workspace.")
    p_exp.add_argument("--output", "-o", default=None, help="Output file path (default: stdout).")
    p_exp.set_defaults(func=cmd_export)

    # import
    p_imp = sub.add_parser("import", help="Import memories from an exported JSON file.")
    p_imp.add_argument("file", help="Path to JSON file.")
    p_imp.add_argument("--workspace", "-w", default=None, help="Override target workspace.")
    p_imp.add_argument("--json", action="store_true", help="Output JSON.")
    p_imp.set_defaults(func=cmd_import)

    # prune
    p_prune = sub.add_parser("prune", help="Deduplicate and prune old low-importance noise.")
    p_prune.add_argument("--workspace", "-w", default=None, help="Scope pruning to a workspace.")
    p_prune.add_argument("--days", type=int, default=None, help="Delete low-importance observations older than N days.")
    p_prune.add_argument("--max-importance", type=int, default=4, help="Max importance eligible for pruning (default: 4).")
    p_prune.add_argument("--keep", type=int, default=500, help="Keep latest N observations (default: 500).")
    p_prune.add_argument("--dedup-only", action="store_true", help="Only remove exact duplicates.")
    p_prune.add_argument("--json", action="store_true", help="Output JSON.")
    p_prune.set_defaults(func=cmd_prune)

    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    with MemoryStore(args.db) as store:
        return int(args.func(store, args))


if __name__ == "__main__":
    raise SystemExit(main())
