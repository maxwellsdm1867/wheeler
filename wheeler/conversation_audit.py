"""Read-only close-time verification of a conversation's files against Neo4j."""

from __future__ import annotations

from pathlib import Path

from wheeler.conversation import inventory
from wheeler.graph.provenance import hash_file
from wheeler.portability import to_portable


def audit(root: Path, config, query) -> dict:
    """query(query_text, parameters) returns dict rows; no writes or inferred edges."""
    root = root.resolve(strict=True)
    if root == config.resolved_project_root or not root.is_relative_to(config.resolved_project_root):
        raise ValueError("Audit requires a dedicated conversation folder inside this project.")
    result = inventory(root)
    aliases: dict[str, list[str]] = {}
    for item in result["files"]:
        path = root / item["path"]
        aliases[item["path"]] = list(dict.fromkeys([
            str(path), to_portable(str(path), config.resolved_roots)[0],
            str(path.relative_to(config.resolved_project_root)),
        ]))
        try:
            item["hash"] = hash_file(path)
        except OSError as exc:
            item["error"] = str(exc)
    try:
        rows = query(
            "MATCH (n) WHERE n.path IN $paths "
            "AND ($project_tag = '' OR n._wheeler_project = $project_tag) "
            "OPTIONAL MATCH (n)-[:WAS_GENERATED_BY]->(x:Execution) "
            "RETURN n.path AS path, n.id AS id, n.hash AS hash, "
            "collect(DISTINCT x.id) AS executions",
            {"paths": sorted({p for paths in aliases.values() for p in paths}),
             "project_tag": config.neo4j.project_tag or ""},
        )
    except Exception as exc:
        result.update({"complete": False, "graph_status": "unavailable", "error": str(exc)})
        return result
    for item in result["files"]:
        matches = [r for r in rows if r["path"] in aliases[item["path"]]]
        item["nodes"] = matches
        problems = []
        if "error" in item:
            problems.append("unreadable")
        if not matches:
            problems.append("unindexed")
        elif len(matches) > 1:
            problems.append("duplicate_path")
        else:
            if matches[0].get("hash") != item.get("hash"):
                problems.append("changed_or_unhashed")
            if not matches[0].get("executions"):
                problems.append("missing_generation_link")
        item["issues"] = problems
    result["graph_status"] = "checked"
    result["complete"] = not result["issues"] and all(not f["issues"] for f in result["files"])
    result["scope"] = "File registration, current hashes, and generation links only; review working-record content and input/semantic links during close."
    return result
