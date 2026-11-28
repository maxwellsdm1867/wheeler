"""Exercise actual host hook payloads and close-time folder reconciliation."""

import json
from pathlib import Path
import subprocess
import sys

from typer.testing import CliRunner

from wheeler.conversation import begin, handle_hook, inventory, state_path
from wheeler.conversation_audit import audit
from wheeler.config import WheelerConfig
from wheeler.graph.provenance import hash_file


def event(project, event_name, tool="", arguments=None, session="task-1"):
    return {"cwd": str(project), "session_id": session,
            "hook_event_name": event_name, "tool_name": tool,
            "tool_input": arguments or {}}


def activate(project, session="task-1"):
    return handle_hook(event(project, "PostToolUse", "mcp__wheeler_core__get_act",
                             {"name": "discuss"}, session))


def test_activation_is_research_scoped_and_resumes_same_folder(tmp_path, monkeypatch):
    monkeypatch.delenv("WHEELER_PROJECT_ROOT", raising=False)
    assert handle_hook(event(tmp_path, "SessionStart")) == {}
    assert not (tmp_path / "analysis_exports").exists()
    assert handle_hook(event(tmp_path, "PostToolUse", "mcp__wheeler_core__get_act",
                             {"name": "backup"})) == {}
    response = activate(tmp_path)
    state = json.loads(state_path(tmp_path, "task-1").read_text())
    working = Path(state["working_record"])
    working.write_text("Scientist chose A; assistant suggested B.\n")
    assert "conversation root" in response["hookSpecificOutput"]["additionalContext"]
    activate(tmp_path)
    handle_hook(event(tmp_path, "SessionStart"))
    assert working.read_text().startswith("Scientist chose A")
    activate(tmp_path, "task-2")
    second = json.loads(state_path(tmp_path, "task-2").read_text())
    assert second["root"] != state["root"]


def test_new_outputs_scoped_existing_source_edits_allowed(tmp_path, monkeypatch):
    monkeypatch.delenv("WHEELER_PROJECT_ROOT", raising=False)
    state = begin(tmp_path, "task-1")
    root = Path(state["root"])
    denied = handle_hook(event(tmp_path, "PreToolUse", "Write", {"file_path": "lost.md"}))
    assert denied["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert handle_hook(event(tmp_path, "PreToolUse", "Write",
                             {"file_path": str(root / "draft.md")})) == {}
    source = tmp_path / "existing.py"
    source.write_text("# source")
    assert handle_hook(event(tmp_path, "PreToolUse", "Edit",
                             {"file_path": str(source)})) == {}
    patch = "*** Begin Patch\n*** Add File: lost.py\n+pass\n*** End Patch"
    assert handle_hook(event(tmp_path, "PreToolUse", "apply_patch", {"command": patch}))[
        "hookSpecificOutput"]["permissionDecision"] == "deny"


def test_inventory_catches_shell_outputs_unknown_types_and_symlinks(tmp_path):
    state = begin(tmp_path, "task-1")
    root = Path(state["root"])
    (root / "plot.html").write_text("figure")
    (root / "table.custom").write_bytes(b"data")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.md").write_text("outside")
    (root / "external").symlink_to(outside, target_is_directory=True)
    listing = inventory(root)
    assert {f["path"] for f in listing["files"]} == {"WORKING.md", "plot.html", "table.custom"}
    assert listing["issues"] == [{"path": "external", "issue": "symlink"}]


def test_stop_is_silent_and_does_not_import_graph_runtime(tmp_path):
    state = begin(tmp_path, "task-1")
    Path(state["root"], "shell-output.csv").write_text("a,b\n1,2")
    # Execute the shipped source as a standalone script, without package imports.
    import wheeler.conversation as module
    result = subprocess.run([sys.executable, "-S", module.__file__], input=json.dumps(
        event(tmp_path, "Stop")), text=True, capture_output=True, cwd=tmp_path)
    assert result.returncode == 0
    assert result.stdout == ""
    report = json.loads(state_path(tmp_path, "task-1").with_suffix(".inventory.json").read_text())
    assert "shell-output.csv" in [f["path"] for f in report["files"]]


def test_missing_session_id_does_not_create_shared_unknown_folder(tmp_path):
    payload = event(tmp_path, "PostToolUse", "mcp__wheeler_core__get_act", {"name": "pair"})
    del payload["session_id"]
    assert handle_hook(payload) == {}
    assert not (tmp_path / "analysis_exports").exists()


def test_explicit_root_and_path_traversal_session_id(tmp_path):
    root = tmp_path / "analysis_exports" / "chosen"
    state = begin(tmp_path, "../../escape", root)
    assert state["root"] == str(root)
    assert state_path(tmp_path, "../../escape").parent == tmp_path / ".wheeler/conversations"


def test_audit_checks_identity_hash_and_provenance_independently(tmp_path):
    root = tmp_path / "conversation"
    root.mkdir()
    for name in ("missing.md", "changed.md", "orphan.md", "complete.md"):
        (root / name).write_text(name)
    config = WheelerConfig(project_root=str(tmp_path))
    seen = {}
    def query(text, params):
        seen.update(params)
        return [
            {"path": str(root / "changed.md"), "id": "W-1", "hash": "old", "executions": ["X-1"]},
            {"path": str(root / "orphan.md"), "id": "W-2", "hash": hash_file(root / "orphan.md"), "executions": []},
            {"path": str(root / "complete.md"), "id": "W-3", "hash": hash_file(root / "complete.md"), "executions": ["X-1"]},
        ]
    report = audit(root, config, query)
    statuses = {f["path"]: f["issues"] for f in report["files"]}
    assert statuses == {"missing.md": ["unindexed"], "changed.md": ["changed_or_unhashed"],
                        "orphan.md": ["missing_generation_link"], "complete.md": []}
    assert report["complete"] is False
    assert "project_tag" in seen


def test_graph_offline_never_reports_complete(tmp_path):
    state = begin(tmp_path, "s")
    def offline(*args):
        raise ConnectionError("offline")
    report = audit(Path(state["root"]), WheelerConfig(project_root=str(tmp_path)), offline)
    assert report["graph_status"] == "unavailable"
    assert report["complete"] is False
    assert len(report["files"]) == 1


def test_cli_begin(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("WHEELER_PROJECT_ROOT", raising=False)
    from wheeler.cli import app
    result = CliRunner().invoke(app, ["conversation", "begin", "--session-id", "cli-task"])
    assert result.exit_code == 0, result.output
    assert Path(json.loads(result.output)["working_record"]).is_file()


def test_audit_complete_and_portable_paths(tmp_path):
    state = begin(tmp_path, "s")
    root = Path(state["root"])
    config = WheelerConfig(project_root=str(tmp_path))
    config.neo4j.project_tag = "this-project"
    from wheeler.portability import to_portable
    path = root / "WORKING.md"
    def query(text, params):
        assert params["project_tag"] == "this-project"
        assert "n._wheeler_project = $project_tag" in text
        return [{"path": to_portable(str(path), config.resolved_roots)[0],
                 "id": "W-1", "hash": hash_file(path), "executions": ["X-1"]}]
    assert audit(root, config, query)["complete"] is True
    path.write_text("updated during conversation")
    old_hash = "stale"
    report = audit(root, config, lambda *_: [{"path": str(path), "id": "W-1",
                   "hash": old_hash, "executions": ["X-1"]}])
    assert report["complete"] is False


def test_legacy_auto_registration_defers_active_conversation(tmp_path, monkeypatch):
    import io
    from unittest.mock import Mock
    from wheeler.hooks import auto_register
    monkeypatch.delenv("WHEELER_PROJECT_ROOT", raising=False)
    begin(tmp_path, "task-1")
    outside = tmp_path / "analysis.py"
    outside.write_text("# an existing source outside the artifact folder")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(event(
        tmp_path, "PostToolUse", "Write", {"file_path": str(outside)}))))
    register = Mock(side_effect=AssertionError("No graph call during conversation"))
    monkeypatch.setattr(auto_register, "_register", register)
    auto_register.main()
    register.assert_not_called()


def test_generated_hook_payloads_and_packaging(tmp_path, monkeypatch):
    from wheeler.build_plugin import build_plugin_files, render_hooks_json
    monkeypatch.delenv("WHEELER_PROJECT_ROOT", raising=False)
    files = build_plugin_files()
    script = tmp_path / "standalone-hook.py"
    script.write_text(files["hooks/wheeler-conversation.py"])
    payload = event(tmp_path, "PostToolUse", "mcp__plugin_wh_wheeler_core__get_act",
                    {"name": "wh:pair"})
    result = subprocess.run([sys.executable, "-S", str(script)], input=json.dumps(payload),
                            capture_output=True, text=True, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["hookSpecificOutput"]["hookEventName"] == "PostToolUse"
    for name in ("SessionStart", "PreToolUse", "PostToolUse", "Stop", "PreCompact", "SessionEnd"):
        groups = render_hooks_json()["hooks"][name]
        assert any("wheeler-conversation.py" in h["command"] for g in groups for h in g["hooks"])


def test_subdirectory_and_symlink_escape(tmp_path, monkeypatch):
    monkeypatch.delenv("WHEELER_PROJECT_ROOT", raising=False)
    state = begin(tmp_path, "task-1")
    root = Path(state["root"])
    (root / "escape").symlink_to(tmp_path, target_is_directory=True)
    subdir = tmp_path / "src"
    subdir.mkdir()
    denied = handle_hook(event(subdir, "PreToolUse", "Write",
                              {"file_path": str(root / "escape/new.md")}))
    assert denied["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert handle_hook(event(subdir, "SessionStart"))["hookSpecificOutput"]["additionalContext"].startswith(
        f"Wheeler conversation root: {root}")
