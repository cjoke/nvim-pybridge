# nvim-pybridge

`nvim-pybridge` fills the gap through MCP server–client: AI edits on live Neovim buffers via `pynvim` (Python library and MCP stdio server).

## Capabilities

- **Connection modes:** safe auto-discovery of running Neovim (`auto`), explicit socket (`from_socket`), embedded headless Neovim (`embed`), or wrap an existing `pynvim.Nvim` inside a remote plugin (`from_nvim`).
- **Surgical & atomic buffer edits:** sliced `read_lines`, `replace_lines`, byte-exact `set_text` (`nvim_buf_set_text`), multi-buffer atomic `apply_edits`, E37-safe `open_buffer`, `open_file`, `save`, and in-process Lua `search`.
- **Yank & registers:** `yank_lines`, `yank_text`, `get_register`, `set_register`.
- **Visual selection:** `visual_selection()` reads active (`v`/`V`/`<C-v>`) or last (`'<`..`'>`) visual selections via `vim.fn.getregion`.
- **Treesitter queries:** `treesitter_query(query, lang=...)` runs S-expression queries in-process using Neovim's Treesitter engine.
- **Undo & Redo:** `undo_break()`, `undo()`, `redo()`, `undo_info()`.
- **Diff:** `diff_with_disk()` and `diff_buffers(a, b)` computed in-process via `vim.diff`.
- **Windows & active editor:** `windows()` and `active_editor_window()` / `active_editor_buffer()` automatically skip `:terminal` and floating windows (resolving `winnr('#')` when chatting from Neovim's `:terminal`).
- **LSP, Quickfix & Extmarks:** `lsp_hover()`, `lsp_definition()`, `lsp_references()`, `lsp_code_actions()`, `apply_lsp_code_action()`, `diagnostics()`, `get_quickfix()` / `set_quickfix()`, and `set_extmark()` / `get_extmarks()` / `clear_extmarks()` for inline highlights and virtual text.
- **Lua escape hatch:** `exec_lua()` and `.raw` access to underlying `pynvim` objects.
- **Reusable skill template:** see [templates/mcp-bridge-skill/SKILL.md](templates/mcp-bridge-skill/SKILL.md) to adapt this workflow pattern for other live-app MCP bridges.
- **Neovim vimdoc & healthcheck:** see [doc/nvim-pybridge.txt](doc/nvim-pybridge.txt) (`:help nvim-pybridge`) and run `:checkhealth nvim-pybridge` inside Neovim to verify your setup.
- **Full configuration guide:** see [docs/configuration.md](docs/configuration.md) for configuring `AGENTS.md`, `SKILL.md`, `mcp_config.json`, `lazy.nvim`, and the Python client.

## Installation

### Option 1: Neovim (`lazy.nvim`) — Recommended all-in-one

Installs the MCP server (`.venv/bin/nvim-pybridge-mcp`), `:help nvim-pybridge`, and `:checkhealth nvim-pybridge`, and keeps everything updated with `:Lazy update`:

```lua
-- ~/.config/nvim/lua/plugins/nvim-pybridge.lua
return {
  {
    "cjoke/nvim-pybridge",
    build = "uv sync",
  },
}
```

Then register the MCP server once (for example with `agy`):

```bash
agy mcp add nvim-pybridge ~/.local/share/nvim/lazy/nvim-pybridge/.venv/bin/nvim-pybridge-mcp
```

Verify inside Neovim with `:checkhealth nvim-pybridge` and `:help nvim-pybridge`.

### Option 2: Standalone MCP server (`uv tool`)

If you don't use `lazy.nvim` and just want `nvim-pybridge-mcp` on your `PATH`:

```bash
uv tool install git+https://github.com/cjoke/nvim-pybridge.git
```

Then point your MCP client at `"command": "nvim-pybridge-mcp"` (upgrade anytime with `uv tool upgrade nvim-pybridge`).

### Option 3: Python library or local clone

```bash
# Add as a dependency in another Python project
uv add git+https://github.com/cjoke/nvim-pybridge.git

# Or clone locally for development
git clone https://github.com/cjoke/nvim-pybridge.git
cd nvim-pybridge && uv sync
```

## Use as a Python library

```python
from nvim_pybridge import NvimPyBridge

# 1. Embed a headless Neovim instance (great for automation & tests)
with NvimPyBridge.embed() as bridge:
    buf = bridge.current_buffer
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
with NvimPyBridge.auto() as bridge:
    print(bridge.buffers())
    print(bridge.visual_selection())
    print(bridge.current_buffer.diff_with_disk())

# 3. Or attach to an explicit socket: nvim --listen /tmp/nvim.sock
# bridge = NvimPyBridge.from_socket("/tmp/nvim.sock")

# 4. Wrap an existing pynvim.Nvim inside a Neovim remote plugin
# bridge = NvimPyBridge.from_nvim(self.nvim)
```

## Use as an MCP server (e.g. with `agy-cli`)

Just start `nvim` normally (no `--listen` flag needed) and register `nvim-pybridge` in `~/.gemini/config/mcp_config.json`:

```json
{
  "mcpServers": {
    "nvim-pybridge": {
      "command": "/home/username/dev/nvim-pybridge/.venv/bin/nvim-pybridge-mcp"
    }
  }
}
```

- When **1** interactive Neovim is open, `nvim-pybridge` connects transparently.
- When **multiple** Neovims are open, it matches by current working directory (`cwd`) or lets you pick via `list_instances` + `connect_instance`.
- Inside Neovim's `:terminal`, `$NVIM` is automatically respected for zero-ambiguity binding.
- Pass `--embed` to run against an embedded headless Neovim over `stdio`, or set `NVIM_PYBRIDGE_SOCKET` to pin a specific socket.

## Development & Tests

```bash
uv run pytest -v
```

## Support

If you find `nvim-pybridge` useful, you can support development with a coffee:

[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-FFDD00?style=flat&logo=buy-me-a-coffee&logoColor=black)](https://buymeacoffee.com/allanolsen)
[![Buy me a coffee (PayPal)](https://img.shields.io/badge/Buy%20me%20a%20coffee-PayPal-00457C?style=flat&logo=paypal&logoColor=white)](https://paypal.me/allanolsen)

## License

[MIT](LICENSE) © 2026 Allan Olsen (cjoke)
