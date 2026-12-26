# TODO & Roadmap

## Done (v0.2.1)

- [x] Add Neovim vimdoc (`doc/nvim-pybridge.txt`, `:help nvim-pybridge`) covering requirements, install, configuration, usage, MCP tools, and troubleshooting

## Done (v0.2.0)

- [x] Rename project and package from `nvim-agent` to `nvim-pybridge` (`NvimPyBridge`, `nvim-pybridge-mcp`, `NVIM_PYBRIDGE_*`)
- [x] E37-safe `open_buffer` with Neovim CWD resolution and `exclude_buffers`
- [x] LSP code actions (`lsp_code_actions`, `apply_lsp_code_action`) applied in memory with native undo
- [x] Multi-buffer atomic in-memory edits (`apply_edits` with two-phase validation, overlap check, bottom-up apply, and single-step undo per buffer)
- [x] Integrate `nvim_pybridge` into `plugger.nvim` via Python module imports (`NvimGateway`)

## Done (v0.1.0)

- [x] Core `NvimPyBridge` + `BufferHandle` Python library over `pynvim` (`embed`, `from_socket`, `from_nvim`, `auto`)
- [x] Safe CWD-aware Neovim socket auto-discovery + `list_instances` / `connect_instance`
- [x] Surgical buffer edits (`read_lines`, `replace_lines`, `set_text`, `search`, `open_file`, `save`)
- [x] Yank & registers (`yank_lines`, `yank_text`, `get_register`, `set_register`)
- [x] Visual selection (`visual_selection` — active and last `'<`..`'>`)
- [x] In-process Treesitter S-expression queries (`treesitter_query`)
- [x] Undo / Redo (`undo_break`, `undo`, `redo`, `undo_info`)
- [x] In-process unified diffs (`diff_with_disk`, `diff_buffers`)
- [x] Window inspection & `:terminal`-safe active editor detection (`windows`, `active_editor_window`)
- [x] LSP queries (`lsp_hover`, `lsp_definition`, `lsp_references`), diagnostics, quickfix list (`get_quickfix`, `set_quickfix`), and extmarks (`set_extmark`, `get_extmarks`, `clear_extmarks`)
- [x] Thin stdio MCP server (`nvim-pybridge-mcp`) with dedicated `pynvim` worker thread
- [x] Global `agy` skill (`.agents/skills/nvim-pybridge/SKILL.md`) and reusable MCP bridge template (`templates/mcp-bridge-skill/SKILL.md`)

## Next

- [ ] Optional: add `--read-only` flag to `nvim-pybridge-mcp` to disable mutating/exec tools (`set_buffer_text`, `replace_buffer_lines`, `apply_edits`, `save_buffer`, `exec_lua`) for sandboxed or untrusted MCP clients
- [ ] Optional: expose MCP resources (`nvim://buffers`, `nvim://buffer/{id}`) alongside tools
- [ ] Optional: add CI workflow (`pytest`, `ruff`, `mypy`) once pushed to a git remote
