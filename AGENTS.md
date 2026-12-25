# nvim-pybridge — Agent Guidelines

## Project Overview
- **Purpose**: `nvim-pybridge` fills the gap between MCP server and client — a Python library (`nvim_pybridge`) and MCP stdio server (`nvim-pybridge-mcp`) for surgical AI edits and live inspection on Neovim buffers via `pynvim`.
- **Primary Stack**: Python >= 3.11, `pynvim >= 0.6.0`, `mcp >= 2.4.0`, `uv` (`uv_build`), and `pytest`.

## Architecture & Key Modules
- **Entrypoint**: `nvim_pybridge.mcp_server:main` (installed as `nvim-pybridge-mcp`).
- **Core Modules**:
  - `src/nvim_pybridge/buffers.py`: `BufferHandle` operations (`read_lines`, `replace_lines`, byte-exact `set_text`, in-process `search`, `treesitter_query`, `undo`/`redo`/`undo_break`, `diff_with_disk`, `yank_*`, `set_extmark`/`get_extmarks`/`clear_extmarks`, and LSP `lsp_hover`/`lsp_definition`/`lsp_references`/`lsp_code_actions`/`apply_lsp_code_action`).
  - `src/nvim_pybridge/client.py`: `NvimPyBridge` connection constructors (`auto`, `from_socket`, `embed`, `from_nvim`), windows/`active_editor_window`, `open_buffer` (E37-safe), registers, `visual_selection`, quickfix, `apply_edits` (two-phase atomic multi-buffer edits), and `exec_lua`.
  - `src/nvim_pybridge/discovery.py`: CWD-aware, user-owned UI Neovim socket auto-discovery and `$NVIM` / `NVIM_PYBRIDGE_SOCKET` resolution.
  - `src/nvim_pybridge/mcp_server.py`: Thin MCP stdio server dispatching all `pynvim` calls onto a dedicated single-worker `ThreadPoolExecutor(max_workers=1)`.
- **Documentation & Skills**:
  - `doc/nvim-pybridge.txt`: Neovim vimdoc (`:help nvim-pybridge`).
  - `docs/configuration.md`: Detailed setup guide (`AGENTS.md`, `SKILL.md`, MCP server, Python client, `lazy.nvim`).
  - `.agents/skills/nvim-pybridge/SKILL.md`: On-demand agent workflow skill.

## Build, Run & Test Commands
- **Install / Sync**: `uv sync`
- **Run MCP Server**: `nvim-pybridge-mcp` (supports `--socket PATH` and `--embed`)
- **Tests**: `uv run pytest -v` (or `.venv/bin/pytest -v`)
- **Validate Vimdoc**: `nvim --headless -u NONE -c 'helptags doc' -c 'qa!'` (do not commit generated `doc/tags`)

## Coding Conventions & Guardrails
- **Surgical & Undo-Safe Edits**: Prefer byte-exact `nvim_buf_set_text` and atomic validated edits over whole-buffer rewrites; wrap logical edits with `undo_break()`.
- **Never Auto-Save User Buffers**: Buffer mutations must remain in memory unless `save()` / `save_buffer` is explicitly invoked.
- **No Shelling Out**: Use `pynvim` RPC / in-process Lua rather than spawning external `nvim` CLI commands for buffer operations.
- **`pynvim` Thread Affinity**: Never invoke `pynvim` directly on an active `asyncio` event loop thread; route calls through a single-worker executor (`_SessionManager`).
- **Docs Hygiene**: Keep `doc/nvim-pybridge.txt` lines `<= 78` columns, avoid hardcoded local usernames/paths (use `/home/username` or `/path/to/nvim-pybridge`), and keep `.serena/`, `.plugger/`, and `doc/tags` out of git.

## Tooling Workflow
- When Serena MCP is active, prefer symbolic tools (`s.lsp.get_symbols_overview`, `s.lsp.find_symbol`, `s.lsp.find_referencing_symbols`, `s.lsp.get_diagnostics_for_file`) before reading full source files.
- Run `pytest -v` before committing changes.
