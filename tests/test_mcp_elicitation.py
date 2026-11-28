"""Destructive MCP tools ask the person through elicitation when the host can.

Drives the real FastMCP servers through fastmcp's in-memory Client, so the
capability negotiation is the real one: a client constructed with an
elicitation_handler declares the capability, one without does not. The graph
call itself is stubbed; what is under test is whether it is reached.
"""

from __future__ import annotations

import json

import pytest
from fastmcp import Client
from fastmcp.client.elicitation import ElicitResult

import wheeler.mcp_mutations as mutations
import wheeler.mcp_ops as ops


@pytest.fixture
def graph_calls(monkeypatch):
    calls = []

    async def fake_execute_tool(name, args, config):
        calls.append((name, args))
        return json.dumps({"status": "deleted", "node_id": args.get("node_id", "")})

    monkeypatch.setattr(mutations.graph_tools, "execute_tool", fake_execute_tool)
    return calls


def _handler(action, seen, answer=True):
    async def handler(message, response_type, params, context):
        seen.append(message)
        if action != "accept":
            return ElicitResult(action=action)
        return response_type(value=answer)
    return handler


def _payload(result):
    return result.structured_content or json.loads(result.content[0].text)


@pytest.mark.asyncio
async def test_delete_proceeds_without_asking_when_host_lacks_elicitation(graph_calls):
    async with Client(mutations.mcp) as c:
        out = _payload(await c.call_tool("delete_node", {"node_id": "F-00000001"}))
    assert out["status"] == "deleted"
    assert [n for n, _ in graph_calls] == ["delete_node"]


@pytest.mark.asyncio
async def test_delete_runs_after_accept(graph_calls):
    seen = []
    async with Client(mutations.mcp, elicitation_handler=_handler("accept", seen)) as c:
        out = _payload(await c.call_tool("delete_node", {"node_id": "F-00000002"}))
    assert out["status"] == "deleted"
    assert "F-00000002" in seen[0]
    assert len(graph_calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["decline", "cancel"])
async def test_delete_is_refused_without_accept(graph_calls, action):
    seen = []
    async with Client(mutations.mcp, elicitation_handler=_handler(action, seen)) as c:
        out = _payload(await c.call_tool("delete_node", {"node_id": "F-00000003"}))
    assert out["status"] == "not_confirmed"
    assert out["action"] == action
    assert graph_calls == [], "the graph must not be touched without approval"


@pytest.mark.asyncio
async def test_handler_error_fails_closed(graph_calls):
    async def broken(message, response_type, params, context):
        raise RuntimeError("terminal went away")
    async with Client(mutations.mcp, elicitation_handler=broken) as c:
        out = _payload(await c.call_tool("delete_node", {"node_id": "F-00000004"}))
    assert out["status"] == "not_confirmed"
    assert graph_calls == []


@pytest.mark.asyncio
async def test_merge_is_refused_on_decline(monkeypatch):
    reached = []

    async def fake_merge(config, keep_id, merge_from_id):
        reached.append((keep_id, merge_from_id))
        return {"status": "merged"}

    monkeypatch.setattr("wheeler.merge.execute_merge", fake_merge)
    seen = []
    async with Client(mutations.mcp, elicitation_handler=_handler("decline", seen)) as c:
        out = _payload(await c.call_tool(
            "execute_merge", {"keep_id": "F-0000000a", "merge_from_id": "F-0000000b"}))
    assert out["status"] == "not_confirmed"
    assert reached == []
    assert "F-0000000b" in seen[0]


@pytest.mark.asyncio
async def test_consistency_repair_declined_returns_the_plan_and_changes_nothing(monkeypatch):
    import wheeler.consistency as consistency
    from wheeler.consistency import ConsistencyReport

    async def fake_check(config):
        return ConsistencyReport()

    async def fake_paths(config):
        return {}

    real_runs = []

    async def fake_repair(config, report, dry_run=True):
        if not dry_run:
            real_runs.append(True)
        return {"dry_run": dry_run, "total": 2, "actions": [
            {"node_id": "F-1", "action": "regenerate_synthesis", "dry_run": True},
            {"node_id": "F-2", "action": "delete_orphaned_synthesis", "dry_run": True},
        ]}

    monkeypatch.setattr(consistency, "check_consistency", fake_check)
    monkeypatch.setattr(consistency, "audit_paths", fake_paths)
    monkeypatch.setattr(consistency, "repair_consistency", fake_repair)
    seen = []
    async with Client(ops.mcp, elicitation_handler=_handler("decline", seen)) as c:
        out = _payload(await c.call_tool("graph_consistency_check", {"repair": True}))
    assert out["status"] == "not_confirmed"
    assert real_runs == []
    assert out["repairs"]["dry_run"] is True
    assert "regenerate 1" in seen[0] and "DELETE 1" in seen[0]


@pytest.mark.asyncio
async def test_ctx_is_not_part_of_the_tool_schema():
    tools = {t.name: t for t in await mutations.mcp.list_tools()}
    tools |= {t.name: t for t in await ops.mcp.list_tools()}
    for name in ("delete_node", "execute_merge", "graph_consistency_check"):
        assert "ctx" not in tools[name].parameters.get("properties", {}), name


@pytest.mark.asyncio
async def test_accepting_with_no_is_still_a_refusal(graph_calls):
    """The form asks yes/no; submitting it with "no" must not delete."""
    seen = []
    async with Client(mutations.mcp, elicitation_handler=_handler("accept", seen, answer=False)) as c:
        out = _payload(await c.call_tool("delete_node", {"node_id": "F-00000005"}))
    assert out["status"] == "not_confirmed"
    assert out["action"] == "answered_no"
    assert graph_calls == []
