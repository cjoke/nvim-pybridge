---
name: <app-bridge-name>
description: >-
  Workflow guide for interacting with live <AppName> sessions via the
  `<app-bridge-name>` MCP server or Python library. Use when reading or
  modifying live/unsaved <AppName> state, inspecting active context or
  selections, running in-app queries, previewing diffs, or undoing edits.
---

# Using `<app-bridge-name>` with <AppName>

> Template skill for live-application MCP bridges (editors, IDEs, DAWs, CAD,
> notebooks, spreadsheets, etc.). Replace `<placeholders>` and prune sections
> that don't apply to your tool.

## When to use `<app-bridge-name>` vs. direct file/CLI tools

- **Use `<app-bridge-name>`** when live in-app state matters:
  - Unsaved / in-memory documents or scratch workspaces
  - Active user context (cursor, selection, focused pane/window, registers/clipboard)
  - In-process intelligence already loaded by `<AppName>` (AST/parser, LSP/analyzer, diagnostics)
  - Live visual feedback and native undo/redo safety
- **Use standard file/CLI tools** for ordinary saved files on disk when no live `<AppName>` state is needed.

## Connecting & instance selection

- **Single instance:** connects transparently on first tool call.
- **Multiple instances:** never guess silently — call `<list_instances_tool>` to inspect open instances (`pid`, `cwd`/workspace, active document), then call `<connect_instance_tool>` to pin the right one.
- **Explicit override:** respect environment variables (e.g. `<APP_BRIDGE_SOCKET>`) or child/embedded flags (`--embed`) for headless automation and tests.

## Best practices

1. **Resolve the right target first:**
   - If the user runs the agent inside an embedded terminal/pane, use `<get_active_document_tool>` (or `<list_views_tool>`) so the terminal pane isn't mistaken for the active document.
2. **Avoid transferring entire large documents over RPC:**
   - Search or query in-process first (`<search_tool>`, `<structured_query_tool>`), then fetch only the needed slice (`<read_range_tool>`).
3. **Make surgical, undoable edits:**
   - Prefer minimal range updates (`<edit_range_tool>`) over whole-document replacement.
   - Start a clean undo boundary (`<undo_break_tool>`) before a logical edit so the user can revert in one step.
4. **Leave saving to the user (unless asked):**
   - Review unsaved changes with `<diff_with_disk_tool>` before calling `<save_tool>`.
