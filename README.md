# nvim-agent

Python library and MCP stdio server for interacting with Neovim buffers via `pynvim`.

## Capabilities

- **Connection modes:** attach to a live Neovim socket (`from_socket`), embed headless Neovim (`embed`), or wrap an existing `pynvim.Nvim` inside a remote plugin (`from_nvim`).
- **Surgical buffer edits:** sliced `read_lines`, `replace_lines`, byte-exact `set_text` (`nvim_buf_set_text`), `open_file`, `save`, and in-process Lua `search`.
- **Yank & registers:** `yank_lines`, `yank_text`, `get_register`, `set_register`.
- **Visual selection:** `visual_selection()` reads active (`v`/`V`/`<C-v>`) or last (`'<`..`'>`) visual selections via `vim.fn.getregion`.
- **Treesitter queries:** `treesitter_query(query, lang=...)` runs S-expression queries in-process using Neovim's Treesitter engine.
- **Undo & Redo:** `undo_break()`, `undo()`, `redo()`, `undo_info()`.
- **Diff:** `diff_with_disk()` and `diff_buffers(a, b)` computed in-process via `vim.diff`.
- **Diagnostics & Lua:** `diagnostics()` and `exec_lua()`.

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

# 2. Attach to a live Neovim started with: nvim --listen /tmp/nvim.sock
with NvimAgent.from_socket("/tmp/nvim.sock") as agent:
    print(agent.buffers())
    print(agent.visual_selection())
    print(agent.current_buffer.diff_with_disk())

# 3. Wrap an existing pynvim.Nvim inside a Neovim remote plugin
# agent = NvimAgent.from_nvim(self.nvim)
```

## Use as an MCP server (e.g. with `agy-cli`)

Start Neovim with a known socket:

```bash
nvim --listen /tmp/nvim.sock
```

Add `nvim-agent` to `~/.gemini/config/mcp_config.json`:

```json
{
  "mcpServers": {
    "nvim-agent": {
      "command": "uv",
      "args": ["run", "--directory", "/home/username/dev/nvim-agent", "nvim-agent-mcp"],
      "env": {
        "NVIM_AGENT_SOCKET": "/tmp/nvim.sock"
      }
    }
  }
}
```

Or pass `--embed` in `args` to run against an embedded headless Neovim instance without a running editor.

## Development & Tests

```bash
uv run pytest -v
```
