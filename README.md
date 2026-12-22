# nvim-agent

Python library and MCP stdio server for interacting with Neovim buffers via `pynvim`.

## Capabilities

- **Connection modes:** safe auto-discovery of running Neovim (`auto`), explicit socket (`from_socket`), embedded headless Neovim (`embed`), or wrap an existing `pynvim.Nvim` inside a remote plugin (`from_nvim`).
- **Surgical buffer edits:** sliced `read_lines`, `replace_lines`, byte-exact `set_text` (`nvim_buf_set_text`), `open_file`, `save`, and in-process Lua `search`.
- **Yank & registers:** `yank_lines`, `yank_text`, `get_register`, `set_register`.
- **Visual selection:** `visual_selection()` reads active (`v`/`V`/`<C-v>`) or last (`'<`..`'>`) visual selections via `vim.fn.getregion`.
- **Treesitter queries:** `treesitter_query(query, lang=...)` runs S-expression queries in-process using Neovim's Treesitter engine.
- **Undo & Redo:** `undo_break()`, `undo()`, `redo()`, `undo_info()`.
- **Diff:** `diff_with_disk()` and `diff_buffers(a, b)` computed in-process via `vim.diff`.
- **Windows & active editor:** `windows()` and `active_editor_window()` / `active_editor_buffer()` automatically skip `:terminal` and floating windows (resolving `winnr('#')` when chatting from Neovim's `:terminal`).
- **LSP, Quickfix & Extmarks:** `lsp_hover()`, `lsp_definition()`, `lsp_references()`, `diagnostics()`, `get_quickfix()` / `set_quickfix()`, and `set_extmark()` / `get_extmarks()` / `clear_extmarks()` for inline highlights and virtual text.
- **Lua escape hatch:** `exec_lua()` and `.raw` access to underlying `pynvim` objects.
- **Reusable skill template:** see [templates/mcp-bridge-skill/SKILL.md](templates/mcp-bridge-skill/SKILL.md) to adapt this workflow pattern for other live-app MCP bridges.
- **Full configuration guide:** see [docs/configuration.md](docs/configuration.md) for configuring `AGENTS.md`, `SKILL.md`, `mcp_config.json`, and the Python client.

## Use as a Python library

```python
from nvim_agent import NvimAgent

# 1. Embed a headless Neovim instance (great for automation & tests)
with NvimAgent.embed() as agent:
    buf = agent.current_buffer
    buf.replace_lines(0, 1, ["local function greet(name)", "  return 'hi ' .. name", "end"])

    # Treesitter query in-process
    captures = buf.treesitter_query("(function_declaration name: (identifier) @fn)", lang="lua")
    print([(c.capture, c.text) for c in captures])  # [('fn', 'greet')]

    # Surgical edit + undo
    buf.undo_break()
    buf.set_text(1, 10, 1, 12, ["hello"])
    buf.yank_lines(0, 3, register="a")
    buf.undo()

# 2. Auto-discover your running Neovim (no --listen flag needed!)
with NvimAgent.auto() as agent:
    print(agent.buffers())
    print(agent.visual_selection())
    print(agent.current_buffer.diff_with_disk())

# 3. Or attach to an explicit socket: nvim --listen /tmp/nvim.sock
# agent = NvimAgent.from_socket("/tmp/nvim.sock")

# 4. Wrap an existing pynvim.Nvim inside a Neovim remote plugin
# agent = NvimAgent.from_nvim(self.nvim)
```

## Use as an MCP server (e.g. with `agy-cli`)

Just start `nvim` normally (no `--listen` flag needed) and register `nvim-agent` in `~/.gemini/config/mcp_config.json`:

```json
{
  "mcpServers": {
    "nvim-agent": {
      "command": "/home/username/dev/nvim-agent/.venv/bin/nvim-agent-mcp"
    }
  }
}
```

- When **1** interactive Neovim is open, `nvim-agent` connects transparently.
- When **multiple** Neovims are open, it matches by current working directory (`cwd`) or lets you pick via `list_instances` + `connect_instance`.
- Inside Neovim's `:terminal`, `$NVIM` is automatically respected for zero-ambiguity binding.
- Pass `--embed` to run against an embedded headless Neovim over `stdio`, or set `NVIM_AGENT_SOCKET` to pin a specific socket.

## Development & Tests

```bash
uv run pytest -v
```
