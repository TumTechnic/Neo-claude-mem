#!/usr/bin/env python3
"""
Neo claude-mem: Native Antigravity lifecycle hook runner.

Handles:
  - session-start : Injects compact workspace memory index via `injectSteps`.
  - post-tool     : Captures concise structured observations for edits/writes/commands.
  - stop          : Summarizes session decisions/actions from transcript + observations.

Always reads camelCase JSON from stdin, writes camelCase JSON to stdout, uses UTF-8,
and catches all unexpected exceptions so hooks never break the agent loop.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

# Ensure sibling mem_store.py is importable regardless of CWD or PYTHONPATH.
_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from mem_store import MemoryStore, normalize_workspace, sanitize_text  # noqa: E402

# Commands that are purely noisy / read-only unless they error.
_TRIVIAL_CMD_PREFIXES = (
    "ls",
    "dir",
    "pwd",
    "cd ",
    "echo ",
    "cat ",
    "type ",
    "get-childitem",
    "get-location",
    "get-content",
    "write-host",
    "cls",
    "clear",
    "whoami",
)

# Avoid recording memory-about-memory CLI/hook invocations.
_SELF_SCRIPT_MARKERS = ("mem_cli.py", "mem_hook.py")


def _configure_stdio() -> None:
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _read_stdin_json() -> dict[str, Any]:
    raw = sys.stdin.read()
    if not raw or not raw.strip():
        return {}
    data = json.loads(raw)
    return data if isinstance(data, dict) else {}


def _emit(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False))
    sys.stdout.flush()


def _extract_workspace(payload: dict[str, Any]) -> str:
    ws_paths = payload.get("workspacePaths")
    if isinstance(ws_paths, list):
        for item in ws_paths:
            if isinstance(item, str) and item.strip():
                return item.strip()
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        return cwd.strip()
    return "global"


def _rel_path(path_str: str, workspace: str) -> str:
    if not path_str:
        return ""
    norm_p = path_str.replace("\\", "/")
    ws_key, _ = normalize_workspace(workspace)
    if ws_key != "global":
        if os.name == "nt":
            if norm_p.lower().startswith(ws_key.rstrip("/") + "/"):
                return norm_p[len(ws_key.rstrip("/")) + 1 :]
        elif norm_p.startswith(ws_key.rstrip("/") + "/"):
            return norm_p[len(ws_key.rstrip("/")) + 1 :]
    return norm_p


def _first_arg(args: dict[str, Any], *keys: str) -> Any:
    for k in keys:
        if k in args and args[k] not in (None, ""):
            return args[k]
    lower_map = {str(k).lower(): v for k, v in args.items()}
    for k in keys:
        lk = k.lower()
        if lk in lower_map and lower_map[lk] not in (None, ""):
            return lower_map[lk]
    return None


def handle_session_start(payload: dict[str, Any]) -> dict[str, Any]:
    workspace = _extract_workspace(payload)
    with MemoryStore() as store:
        context = store.build_session_context(workspace)
    if not context:
        return {}
    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": context,
                }
            }
        ]
    }


def _classify_command(cmd: str, error: str) -> tuple[str, int] | None:
    low = cmd.strip().lower()
    if not low:
        return None
    if any(marker in low for marker in _SELF_SCRIPT_MARKERS):
        return None
    if error:
        return ("bugfix", 6)
    if any(low == p.strip() or low.startswith(p) for p in _TRIVIAL_CMD_PREFIXES):
        return None
    high_signal = (
        "pytest",
        "unittest",
        "npm test",
        "pnpm test",
        "yarn test",
        "cargo test",
        "go test",
        "jest",
        "vitest",
        "git commit",
        "git merge",
        "git rebase",
        "docker",
        "build",
        "migrate",
        "deploy",
        "pip install",
        "npm install",
    )
    if any(k in low for k in high_signal):
        return ("command", 5)
    return ("command", 3)


def handle_post_tool(payload: dict[str, Any]) -> dict[str, Any]:
    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, dict):
        return {}

    tool_name = str(tool_call.get("name") or "").strip().lower()
    args = tool_call.get("args")
    if not isinstance(args, dict):
        args = {}

    error = str(payload.get("error") or "").strip()
    workspace = _extract_workspace(payload)
    conversation_id = str(payload.get("conversationId") or "")

    title = ""
    content = ""
    tag = "change"
    importance = 5
    files: list[str] = []

    if tool_name in ("edit_file", "replace_file_content", "multi_replace_file_content"):
        raw_path = str(_first_arg(args, "Path", "TargetFile", "path", "file_path") or "")
        rel = _rel_path(raw_path, workspace)
        if rel:
            files.append(rel)
        edits = _first_arg(args, "Edits", "ReplacementChunks", "edits")
        edit_count = len(edits) if isinstance(edits, list) and edits else 1
        title = f"Edited {rel or 'file'}" + (f" ({edit_count} edits)" if edit_count > 1 else "")
        details = [f"Tool: {tool_name}", f"File: {rel or raw_path or 'unknown'}", f"Edits: {edit_count}"]
        if error:
            details.append(f"Error: {error}")
            tag = "bugfix"
            importance = 6
        else:
            tag = "change"
            importance = 5
        content = "\n".join(details)

    elif tool_name in ("write_file", "write_to_file"):
        raw_path = str(_first_arg(args, "Path", "TargetFile", "path", "file_path") or "")
        rel = _rel_path(raw_path, workspace)
        if rel:
            files.append(rel)
        body = str(_first_arg(args, "Content", "CodeContent", "content") or "")
        line_count = len(body.splitlines()) if body else 0
        overwrite = bool(_first_arg(args, "Overwrite", "overwrite"))
        append = bool(_first_arg(args, "Append", "append"))
        action = "Appended to" if append else ("Overwrote" if overwrite else "Created")
        title = f"{action} {rel or 'file'}"
        details = [
            f"Tool: {tool_name}",
            f"File: {rel or raw_path or 'unknown'}",
            f"Lines: {line_count}",
        ]
        if error:
            details.append(f"Error: {error}")
            tag = "bugfix"
            importance = 6
        else:
            tag = "feature" if action == "Created" else "change"
            importance = 5
        content = "\n".join(details)

    elif tool_name == "run_command":
        cmd_raw = str(_first_arg(args, "CommandLine", "command", "cmd") or "").strip()
        classified = _classify_command(cmd_raw, error)
        if classified is None:
            return {}
        tag, importance = classified
        cmd_clean = sanitize_text(" ".join(cmd_raw.split()), redact_secrets=True, max_len=160)
        if error:
            title = f"Command failed: {cmd_clean[:100]}"
            content = f"Command: {cmd_clean}\nError: {sanitize_text(error, redact_secrets=True, max_len=600)}"
        else:
            title = f"Ran: {cmd_clean[:110]}"
            content = f"Command: {cmd_clean}"
    else:
        if not error:
            return {}
        title = f"Tool error in {tool_name or 'unknown'}"
        content = f"Tool: {tool_name}\nError: {sanitize_text(error, redact_secrets=True, max_len=600)}"
        tag = "bugfix"
        importance = 6

    if not title:
        return {}

    with MemoryStore() as store:
        store.save(
            workspace=workspace,
            title=title,
            content=content,
            tag=tag,
            importance=importance,
            kind="observation",
            conversation_id=conversation_id,
            files=files,
            redact_secrets=True,
            dedup_window_seconds=1800,
        )
    return {}


def _extract_text_from_entry(obj: Any) -> str:
    if isinstance(obj, str):
        return obj
    if isinstance(obj, list):
        parts = [_extract_text_from_entry(item) for item in obj]
        return " ".join(p for p in parts if p)
    if isinstance(obj, dict):
        for key in ("text", "content", "message", "userMessage", "response", "output", "summary"):
            if key in obj and obj[key]:
                val = _extract_text_from_entry(obj[key])
                if val:
                    return val
    return ""


def _parse_transcript(transcript_path: str, workspace: str) -> dict[str, Any]:
    """Extract lightweight user prompts, assistant takeaways, files, and commands from JSONL."""
    result: dict[str, Any] = {
        "user_prompts": [],
        "assistant_notes": [],
        "files": [],
        "commands": [],
    }
    if not transcript_path:
        return result
    p = Path(transcript_path)
    if not p.is_file():
        return result

    seen_files: set[str] = set()
    seen_cmds: set[str] = set()
    try:
        # Read at most the last ~512 KB so huge transcripts stay instant.
        size = p.stat().st_size
        with p.open("r", encoding="utf-8", errors="replace") as fh:
            if size > 512_000:
                fh.seek(size - 512_000)
                fh.readline()  # discard partial line
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, dict):
                    continue

                role = str(
                    rec.get("role")
                    or rec.get("type")
                    or rec.get("stepType")
                    or rec.get("kind")
                    or ""
                ).lower()

                if "user" in role and "tool" not in role:
                    txt = _extract_text_from_entry(rec)
                    txt = sanitize_text(" ".join(txt.split()), redact_secrets=True, max_len=240)
                    if txt and txt not in result["user_prompts"]:
                        result["user_prompts"].append(txt)

                elif any(k in role for k in ("assistant", "model", "response", "planner")):
                    txt = _extract_text_from_entry(rec)
                    txt = sanitize_text(" ".join(txt.split()), redact_secrets=True, max_len=400)
                    if txt:
                        result["assistant_notes"].append(txt)

                # Extract tool calls embedded in transcript lines if any
                tool_calls = rec.get("toolCalls") or rec.get("tool_calls") or []
                if isinstance(rec.get("toolCall"), dict):
                    tool_calls = [rec["toolCall"]]
                if isinstance(tool_calls, list):
                    for tc in tool_calls:
                        if not isinstance(tc, dict):
                            continue
                        tname = str(tc.get("name") or "").lower()
                        targs = tc.get("args") or tc.get("arguments") or {}
                        if isinstance(targs, str):
                            try:
                                targs = json.loads(targs)
                            except ValueError:
                                targs = {}
                        if not isinstance(targs, dict):
                            continue
                        if tname in ("edit_file", "write_file", "replace_file_content", "write_to_file"):
                            fp = str(_first_arg(targs, "Path", "TargetFile", "path", "file_path") or "")
                            rel = _rel_path(fp, workspace)
                            if rel and rel not in seen_files:
                                seen_files.add(rel)
                                result["files"].append(rel)
                        elif tname == "run_command":
                            cmd = str(_first_arg(targs, "CommandLine", "command", "cmd") or "").strip()
                            if cmd and not any(m in cmd.lower() for m in _SELF_SCRIPT_MARKERS):
                                clean_cmd = sanitize_text(" ".join(cmd.split()), redact_secrets=True, max_len=100)
                                if clean_cmd and clean_cmd not in seen_cmds:
                                    seen_cmds.add(clean_cmd)
                                    result["commands"].append(clean_cmd)
    except OSError:
        return result

    return result


def handle_stop(payload: dict[str, Any]) -> dict[str, Any]:
    workspace = _extract_workspace(payload)
    conversation_id = str(payload.get("conversationId") or "")
    transcript_path = str(payload.get("transcriptPath") or "")
    last_user_input = sanitize_text(
        " ".join(str(payload.get("lastUserInput") or "").split()),
        redact_secrets=True,
        max_len=240,
    )
    termination_reason = str(payload.get("terminationReason") or "")
    stop_error = sanitize_text(str(payload.get("error") or ""), redact_secrets=True, max_len=300)

    transcript_info = _parse_transcript(transcript_path, workspace)

    with MemoryStore() as store:
        obs = store.get_by_conversation(
            conversation_id, workspace=workspace, kind="observation", limit=50
        )

        # Combine files and actions from captured observations + transcript
        all_files: list[str] = []
        seen_files: set[str] = set()
        for item in obs:
            for f in item.get("files") or []:
                if f not in seen_files:
                    seen_files.add(f)
                    all_files.append(f)
        for f in transcript_info["files"]:
            if f not in seen_files:
                seen_files.add(f)
                all_files.append(f)

        errors = [item["title"] for item in obs if item.get("tag") == "bugfix"]
        if stop_error:
            errors.append(f"Session stopped with error: {stop_error}")

        commands = [
            item["title"] for item in obs if item.get("tag") == "command"
        ]
        for c in transcript_info["commands"]:
            label = f"Ran: {c}"
            if label not in commands:
                commands.append(label)

        goal = last_user_input or (
            transcript_info["user_prompts"][0] if transcript_info["user_prompts"] else ""
        )
        takeaway = (
            transcript_info["assistant_notes"][-1]
            if transcript_info["assistant_notes"]
            else ""
        )

        # If nothing meaningful happened in this session, skip writing empty noise.
        if not (goal or all_files or commands or errors or takeaway):
            return {}

        title_base = goal or (
            f"Updated {', '.join(all_files[:2])}" if all_files else "Session activity summary"
        )
        title = f"Session: {title_base[:110]}"

        sections: list[str] = []
        if goal:
            sections.append(f"Goal: {goal}")
        if all_files:
            listed = ", ".join(all_files[:10])
            extra = f" (+{len(all_files) - 10} more)" if len(all_files) > 10 else ""
            sections.append(f"Files changed: {listed}{extra}")
        if commands:
            sections.append(f"Commands: {'; '.join(commands[:6])}")
        if errors:
            sections.append(f"Issues/errors: {'; '.join(errors[:4])}")
        if takeaway:
            sections.append(f"Outcome: {takeaway[:500]}")
        if termination_reason and termination_reason != "NO_TOOL_CALL":
            sections.append(f"Termination: {termination_reason}")

        summary_content = "\n".join(sections)

        store.upsert_session_summary(
            workspace=workspace,
            conversation_id=conversation_id,
            title=title,
            content=summary_content,
            files=all_files[:20],
            importance=7,
        )

        # Lightweight housekeeping: remove exact duplicate observations & cap noise
        store.prune(workspace=workspace, max_importance=3, keep_latest=400)

    return {}


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = argv if argv is not None else sys.argv[1:]
    event = args[0].strip().lower() if args else ""

    try:
        payload = _read_stdin_json()
        if event in ("session-start", "sessionstart"):
            result = handle_session_start(payload)
        elif event in ("post-tool", "posttooluse"):
            result = handle_post_tool(payload)
        elif event == "stop":
            result = handle_stop(payload)
        else:
            result = {}
        _emit(result)
    except Exception:
        # Never fail or emit non-JSON to stdout so the agent loop is never disrupted.
        _emit({})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
