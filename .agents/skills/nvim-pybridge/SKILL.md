---
name: nvim-pybridge
description: >-
  Workflow guide for interacting with live Neovim buffers via the `nvim-pybridge`
  MCP server or Python library. Use when inspecting or editing unsaved buffers,
  reading visual selections, yanking/reading registers, running Treesitter
  queries, checking LSP diagnostics, viewing buffer diffs, or undoing edits.
---

# Using `nvim-pybridge` with Neovim

## When to use `nvim-pybridge` vs. normal file tools

- **Use `nvim-pybridge`** when working with **live editor state**:
  - Unsaved / modified buffers or scratch buffers
  - The user's active or last visual selection (`get_visual_selection`)
  - Cursor position (`get_cursor_context`) and Neovim registers (`get_register`, `yank_lines`, `yank_text`)
  - Structural queries via Neovim's Treesitter engine (`treesitter_query`)
  - Live LSP intelligence (`get_diagnostics`, `lsp_hover`, `lsp_definition`, `lsp_references`)
  - Quickfix lists (`get_quickfix`, `set_quickfix`) and inline visual annotations (`set_extmark`, `clear_extmarks`)
  - Unified diffs of unsaved buffer changes vs. disk (`diff_buffer_with_disk`) or between buffers (`diff_buffers`)
  - Edits that should appear live in Neovim with clean native undo (`undo_break`, `undo`, `redo`)
- **Use normal file tools** for ordinary saved files on disk when no live Neovim state is needed.

## Connecting to Neovim

- `nvim-pybridge` automatically discovers your running interactive Neovim instance (no `--listen` flag required).
- If `$NVIM` is set (for example when running inside Neovim's `:terminal`), it locks directly onto that instance.
- If multiple Neovim windows are open and ambiguous, call `list_instances` to inspect each instance's `cwd` and open buffers, then call `connect_instance(socket)` to pin the right one for the session.

## Best practices

0. **Finding the code buffer when the user is in `:terminal`:**
   - Prefer `get_active_editor` (or `list_windows`) over `get_cursor_context` when the user says "this buffer" / "the active buffer" — it skips `:terminal` and floating windows and resolves the code window they just switched from (`winnr('#')`).
1. **Avoid pulling entire large buffers over RPC:**
   - Use `search_buffer` or `treesitter_query` to locate exact rows/columns inside Neovim first.
   - Use `read_buffer_lines(start=..., end=...)` to read only the needed window.
2. **Make surgical edits:**
   - Prefer `set_buffer_text` (byte-exact `nvim_buf_set_text`) for word/character changes — it preserves undo history, marks, extmarks, and sends minimal incremental diffs to LSP/Treesitter.
   - Call `undo_break` before starting a logical group of edits if you want the user (or agent) to be able to `undo` it cleanly in one step.
3. **Inspect before saving:**
   - Use `diff_buffer_with_disk` to review unsaved buffer modifications before calling `save_buffer`.
4. **Registers & visual selection:**
   - Use `get_visual_selection` to read what the user highlighted (`v`, `V`, `<C-v>`).
   - Use `yank_lines` / `yank_text` or `set_register` to place text into Neovim registers (e.g. `"` or `+`) without moving the user's cursor.
