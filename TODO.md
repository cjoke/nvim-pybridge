# TODO & Roadmap

## Done (v0.1.0)

- [x] Core `NvimPyBridge` + `BufferHandle` Python library over `pynvim` (`embed`, `from_socket`, `from_nvim`, `auto`)
- [x] Safe CWD-aware Neovim socket auto-discovery + `list_instances` / `connect_instance`
- [x] Surgical buffer edits (`read_lines`, `replace_lines`, `set_text`, `search`, `open_file`, `open_buffer`, `save`)
- [x] Yank & registers (`yank_lines`, `yank_text`, `get_register`, `set_register`)
- [x] Visual selection (`visual_selection` — active and last `'<`..`'>`)
- [x] In-process Treesitter S-expression queries (`treesitter_query`)
- [x] Undo / Redo (`undo_break`, `undo`, `redo`, `undo_info`)
- [x] In-process unified diffs (`diff_with_disk`, `diff_buffers`)
- [x] Window inspection & `:terminal`-safe active editor detection (`windows`, `active_editor_window`)
- [x] LSP queries (`lsp_hover`, `lsp_definition`, `lsp_references`, `lsp_code_actions`, `apply_lsp_code_action`), diagnostics, quickfix list (`get_quickfix`, `set_quickfix`), and extmarks (`set_extmark`, `get_extmarks`, `clear_extmarks`)
- [x] Multi-buffer atomic in-memory edits (`apply_edits` with two-phase validation, overlap check, bottom-up apply, and single-step undo per buffer)
- [x] Thin stdio MCP server (`nvim-pybridge-mcp`) with dedicated `pynvim` worker thread
- [x] Global `agy` skill (`.agents/skills/nvim-pybridge/SKILL.md`) and reusable MCP bridge template (`templates/mcp-bridge-skill/SKILL.md`)
- [x] Integrate `nvim_pybridge` into `plugger.nvim` via Python module imports (`NvimGateway`)

## Next

- [ ] Optional: expose MCP resources (`nvim://buffers`, `nvim://buffer/{id}`) alongside tools
- [ ] Optional: add CI workflow (`pytest`, `ruff`, `mypy`) once pushed to a git remote
