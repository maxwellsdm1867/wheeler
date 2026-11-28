# Conversation artifact folders

Research conversations share one persistent output folder across Wheeler acts.
The default is `analysis_exports/conversation-<host-session-digest>/`, extending
the existing execution-export convention. `WORKING.md` holds decisions, open
questions, source context and input/output paths as the conversation develops.
It is a working record maintained by the agent, not an automatically transcribed
conversation. Persist important context at natural pauses before it is lost.

## Lifecycle

The first research `get_act` call activates the folder through a PostToolUse hook.
Unrelated coding sessions and administrative acts do not activate it. Different
host sessions get different directories. Resume and post-compaction SessionStart
events restore the same directory. State is per conversation, never a global
"current conversation" pointer.

New research files belong below this root, including plans, notes, drafts,
figures, scripts, data and the closing synthesis. Existing files can still be
read or edited in place. Older act path templates describe destinations *within*
the conversation root. Existing artifacts are found by their registered graph
paths; outside-file indexing is intentionally deferred.

The standalone Python hook requires only Python 3 and its standard library.
It performs no model calls and no database calls. PreToolUse checks new paths in
Write/Edit and Codex apply_patch Add File/Move to operations. It does not parse
arbitrary shell commands or intercept every external application's writes.
Stop, PreCompact and SessionEnd quietly save a fresh filesystem inventory,
including script-generated files and unknown extensions, outside the artifact
root. They do not force an extra model turn or claim graph completeness.

The plugin generator bundles the hook for both hosts, with CLAUDE_PLUGIN_ROOT
and PLUGIN_ROOT resolution. Hosts must support and load these hook events.
Codex requires the user to review and trust plugin hook definitions; installation
alone does not activate them. See [Codex hooks](https://learn.chatgpt.com/docs/hooks)
and [plugin packaging](https://developers.openai.com/plugins/build/plugins).
Runtime payload compatibility is tested locally; that is not a live host test.

## Explicit folder or fallback without hooks

```sh
wheeler conversation begin --session-id <actual-host-task-id>
wheeler conversation begin --session-id <actual-host-task-id> --root analysis_exports/my-investigation
```

Choose the explicit root at initial setup. Both commands are alternatives, not
successive setup steps. An existing session resumes its original root and rejects
an accidental root change. Without an available host ID, omit `--session-id` and
retain the generated ID and root across acts. There is no synthetic shared
"unknown" session. Explicit roots must be dedicated directories inside the
current Wheeler project. No existing files are moved or overwritten.

The shared `workspace_note` returned by `get_act` supplies this fallback and the
working-record convention. Hook-free hosts have the convention and close audit,
but no automatic path enforcement or lifecycle inventory.

## Close checks disk against the graph

```sh
wheeler conversation audit --root analysis_exports/my-investigation
```

This read-only command enumerates the directory afresh, hashes every regular
file, and queries Neo4j for matching paths and generation links. It reports:

- unindexed files;
- changed or unhashed files;
- duplicate path registrations;
- missing WAS_GENERATED_BY links;
- unreadable files, traversal errors and symlinks (never followed);
- graph unavailability, explicitly distinct from an empty graph.

Exit status is zero only when these mechanical checks pass. It performs no
automatic graph mutations. At close the agent reads the working record and
artifacts, registers missing files and substantive entries, reconstructs supported
input/output relationships from the available evidence, and reruns the audit
after writing and registering the synthesis. Unchanged ensure_artifact calls do
not repair missing links, so provenance must be checked independently.

A passing file audit does not establish semantic coverage of every paragraph,
correct scientific conclusions, or completeness of every USED/semantic edge.
Close reports this content/provenance review separately and leaves unsupported
relationships unresolved. It scopes the sweep to this conversation rather than
collecting unrelated work solely because it shares a time window.
