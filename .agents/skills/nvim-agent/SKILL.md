---
name: nvim-agent
description: >-
  Workflow guide for interacting with live Neovim buffers via the `nvim-agent`
  MCP server or Python library. Use when inspecting or editing unsaved buffers,
  reading visual selections, yanking/reading registers, running Treesitter
  queries, checking LSP diagnostics, viewing buffer diffs, or undoing edits.
---

# Using `nvim-agent` with Neovim

## When to use `nvim-agent` vs. normal file tools

- **Use `nvim-agent`** when working with **live editor state**:
  - Unsaved / modified buffers or scratch buffers
  - The user's active or last visual selection (`get_visual_selection`)
  - Cursor position (`get_cursor_context`) and Neovim registers (`get_register`, `yank_lines`, `yank_text`)
  - Structural queries via Neovim's Treesitter engine (`treesitter_query`)
  - Live LSP diagnostics (`get_diagnostics`)
  - Unified diffs of unsaved buffer changes vs. disk (`diff_buffer_with_disk`) or between buffers (`diff_buffers`)
  - Edits that should appear live in Neovim with clean native undo (`undo_break`, `undo`, `redo`)
- **Use normal file tools** for ordinary saved files on disk when no live Neovim state is needed.

## Best practices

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
