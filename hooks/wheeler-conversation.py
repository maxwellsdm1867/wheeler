"""Conversation artifact folders and a stdlib-only lifecycle hook.

This file also ships verbatim as a standalone plugin hook. Keep imports at
module scope stdlib-only: recording a directory must not load Neo4j or an LLM.
Graph verification is an explicit close-time operation in conversation_audit.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys
import uuid


RESEARCH_ACTS = frozenset({
    "start", "ask", "chat", "discuss", "pair", "plan", "execute", "write",
    "compile", "note", "pause", "resume", "close", "reconvene", "lesson",
})

WORKSPACE_NOTE = """Conversation artifact workspace: keep one output root across acts.
The conversation hook supplies the root. If none was supplied, run
`wheeler conversation begin --session-id <actual-host-task-id>` once before
creating artifacts (omit --session-id to generate an ID if the host exposes none;
retain the returned root). An explicit --root selects another folder.
All NEW research files, including the working record, plans, drafts, scripts,
figures and close synthesis, go below that root. Historical act path templates
(.plans/, .notes/, analysis_exports/, .wheeler/sessions/) describe subfolders or
filenames within this root, not additional project-level output destinations.
Existing source files may still be read or edited in place. Resolve existing
plans/documents through their graph paths. Do not move or index outside files
as part of the folder sweep. Maintain WORKING.md at natural pauses with decisions,
uncertainties, inputs/outputs and who contributed them, preserving tentative
status. Reuse an existing working document if the scientist specified one.
At close, run `wheeler conversation audit --root <root>`, read the working record,
index missing artifacts and substantive entries, and infer provenance only from
available conversation/file evidence. Repeat audit after the synthesis is saved.
An audit verifies files/hashes/generation links; it cannot certify semantic
coverage of the prose. No separate conversational checker runs each turn."""


def project_root(cwd: Path) -> Path:
    """Match Wheeler's project discovery without importing its runtime."""
    explicit = os.environ.get("WHEELER_PROJECT_ROOT")
    if explicit:
        return Path(explicit).expanduser().resolve()
    cwd = cwd.resolve()
    for candidate in (cwd, *cwd.parents):
        if (candidate / "wheeler.yaml").is_file() or (candidate / ".wheeler").is_dir():
            return candidate
    return cwd


def state_path(project: Path, session_id: str) -> Path:
    # Never use a host-supplied ID as a filesystem path.
    key = hashlib.sha256(session_id.encode()).hexdigest()[:24]
    return project / ".wheeler" / "conversations" / f"{key}.json"


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def begin(project: Path, session_id: str, root: Path | None = None) -> dict:
    project = project.resolve()
    state_file = state_path(project, session_id)
    if state_file.exists():
        state = json.loads(state_file.read_text())
        if root is not None and root.resolve() != Path(state["root"]):
            raise ValueError("This conversation already has a root; resume it or use a new session ID.")
        return state
    root = (root or project / "analysis_exports" / f"conversation-{state_file.stem}").resolve()
    if root == project or not root.is_relative_to(project):
        raise ValueError("The conversation root must be a dedicated folder inside the project.")
    root.mkdir(parents=True, exist_ok=True)
    working = root / "WORKING.md"
    try:
        with working.open("x", encoding="utf-8") as stream:
            stream.write("# Working record\n\nKeep decisions, open questions, input/output paths, "
                         "and their source context here as the conversation develops.\n")
    except FileExistsError:
        pass
    state = {"session_id": session_id, "project": str(project), "root": str(root),
             "working_record": str(working)}
    write_json(state_file, state)
    return state


def inventory(root: Path) -> dict:
    """Fresh recursive inventory, including shell-generated and unknown file types.

    Never follow symlinks. Surface them as unresolved rather than indexing an
    outside target. No extension allowlist can silently hide a research file.
    """
    root = root.resolve(strict=True)
    files: list[dict] = []
    issues: list[dict] = []
    for directory, dirs, names in os.walk(root, followlinks=False, onerror=lambda e: issues.append(
        {"path": e.filename, "issue": str(e)}
    )):
        parent = Path(directory)
        for name in list(dirs):
            if (parent / name).is_symlink():
                issues.append({"path": str((parent / name).relative_to(root)), "issue": "symlink"})
                dirs.remove(name)
        for name in sorted(names):
            path = parent / name
            relative = str(path.relative_to(root))
            if path.is_symlink():
                issues.append({"path": relative, "issue": "symlink"})
                continue
            try:
                stat = path.stat()
                if not path.is_file():
                    issues.append({"path": relative, "issue": "not a regular file"})
                    continue
                files.append({"path": relative, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns})
            except OSError as exc:
                issues.append({"path": relative, "issue": str(exc)})
    return {"root": str(root), "files": sorted(files, key=lambda f: f["path"]), "issues": issues}


def _context(event: str, state: dict) -> dict:
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext":
        f"Wheeler conversation root: {state['root']}\n"
        f"Working record: {state['working_record']}\n{WORKSPACE_NOTE}"}}


def _new_paths(tool: str, arguments: dict) -> list[str]:
    if tool in {"Write", "Edit"}:
        path = arguments.get("file_path") or arguments.get("path")
        return [path] if isinstance(path, str) else []
    if tool == "apply_patch":
        patch = arguments.get("command", "")
        if not isinstance(patch, str):
            return []
        return [line.split(": ", 1)[1] for line in patch.splitlines()
                if line.startswith(("*** Add File: ", "*** Move to: "))]
    return []


def handle_hook(data: dict) -> dict:
    session_id = data.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        return {}  # Never conflate unrelated conversations under "unknown".
    cwd = Path(data.get("cwd") or os.getcwd()).resolve()
    project = project_root(cwd)
    state_file = state_path(project, session_id)
    event = data.get("hook_event_name")
    arguments = data.get("tool_input") or {}
    if not isinstance(arguments, dict):
        arguments = {}
    tool = data.get("tool_name", "")
    if event == "PostToolUse" and "wheeler_core" in tool and tool.endswith("__get_act"):
        name = str(arguments.get("name", "")).removeprefix("/").removeprefix("wh:")
        if name not in RESEARCH_ACTS:
            return {}
        response = data.get("tool_response")
        if isinstance(response, dict) and (response.get("isError") or response.get("error")):
            return {}
        # First research act activates the workspace, not arbitrary coding chats.
        state = begin(project, session_id)
        return _context(event, state)
    if not state_file.exists():
        return {}
    state = json.loads(state_file.read_text())
    root = Path(state["root"]).resolve(strict=True)
    if event == "SessionStart":
        return _context(event, state)
    if event == "PreToolUse":
        for raw_path in _new_paths(tool, arguments):
            path = Path(raw_path).expanduser()
            path = (path if path.is_absolute() else cwd / path).resolve()
            if not path.exists() and not path.is_relative_to(root):
                return {"hookSpecificOutput": {
                    "hookEventName": event, "permissionDecision": "deny",
                    "permissionDecisionReason": f"New research artifacts belong under {root}. "
                    "Use that directory, or explicitly select a different conversation workspace. "
                    "Existing source files may be edited in place.",
                }}
    if event in {"Stop", "SessionEnd", "PreCompact"}:
        # Silent filesystem work only. No model continuation and no database call.
        write_json(state_file.with_suffix(".inventory.json"), inventory(root))
    return {}


def main() -> None:
    try:
        data = json.load(sys.stdin)
        result = handle_hook(data) if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError) as exc:
        result = {"systemMessage": f"Wheeler conversation folder check unavailable: {exc}"}
    if result:
        print(json.dumps(result))


if __name__ == "__main__":
    main()
