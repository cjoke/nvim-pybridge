# Configuration Guide: `AGENTS.md`, `SKILL.md`, MCP Server & Python Client

This guide explains how the four pieces fit together when using `nvim-pybridge` (or building a similar live-app MCP bridge) with Antigravity (`agy`).

## At a Glance: What Goes Where?

| Piece | File / Location | Loaded When | Purpose |
| :--- | :--- | :--- | :--- |
| **Rules (`AGENTS.md`)** | `AGENTS.md` or `GEMINI.md` (repo root or subdirs) | Always active for that directory & subdirs | Project conventions, guardrails, coding style, repo structure |
| **Skills (`SKILL.md`)** | `.agents/skills/<name>/SKILL.md` (project) or `~/.gemini/config/skills/<name>/SKILL.md` (global) | On-demand (progressive disclosure via `description`) | Step-by-step tool workflows, runbooks, best practices |
| **MCP Server** | `~/.gemini/config/mcp_config.json` (global) or `plugins/<name>/mcp_config.json` | Spawned by `agy` server | Exposes live typed tools (`read_buffer_lines`, `set_buffer_text`, etc.) over stdio/HTTP |
| **Python Client** | `from nvim_pybridge import NvimPyBridge` | Imported by Python scripts / plugins / tests | Direct object/module API over `pynvim` (zero MCP required) |
| **Neovim Plugin (`lazy.nvim`)** | `~/.config/nvim/lua/plugins/nvim-pybridge.lua` | Neovim startup | Adds repo to `rtp`, runs `:helptags` (`:help nvim-pybridge`), exposes `:checkhealth nvim-pybridge`, and builds `.venv` |

---

## 1. Configuring `AGENTS.md` (Rules)

`AGENTS.md` (or `GEMINI.md`) defines **always-on rules** for a directory and its subdirectories. Antigravity walks up from your current working directory to the repository root, loads each file once (deduplicated), and applies them automatically.

### Where to put it
- Repo-wide rules: `<repo>/AGENTS.md`
- Subdirectory-specific rules: `<repo>/subdir/AGENTS.md` (inherits parent rules too)

### Format & limits
- Plain Markdown (optional YAML `description` / `summary` frontmatter).
- Keep files concise (per-file cap is **24 KB**; always-on rules share a **20,000-token** budget).

### Example `AGENTS.md`

```markdown
# Project Rules

- Use `uv run pytest` to run tests.
- Keep modules typed (`from __future__ import annotations`).
- When editing live Neovim buffers in this repo, make surgical edits via
  `nvim-pybridge` with `undo_break` and leave buffers unsaved for review.
- Never commit secrets or `.env` files.
```

> **Rule of thumb:** Put *always-true constraints* in `AGENTS.md`. Put *multi-step tool procedures* in `SKILL.md` so they don't spend context tokens on unrelated tasks.

---

## 2. Configuring `SKILL.md` (On-Demand Workflows)

Skills use **progressive disclosure**: `agy` only sees each skill's `name` and `description` up front, and loads the full `SKILL.md` only when a user request matches.

### Directory layout

```text
<root>/skills/<skill-name>/
├── SKILL.md          # Required: YAML frontmatter + concise instructions
├── references/       # Optional: bulky reference docs linked from SKILL.md
├── scripts/          # Optional: helper scripts
└── examples/         # Optional: sample inputs/outputs
```

### Discovery locations (highest to lowest priority)
1. **Project-local (checked into VCS):** `<repo>/.agents/skills/<skill-name>/SKILL.md`
2. **Global (machine-wide, all projects):** `~/.gemini/config/skills/<skill-name>/SKILL.md`

To make a repo skill global while keeping a single source of truth, symlink it:

```bash
mkdir -p ~/.gemini/config/skills
ln -sfn /home/username/dev/nvim-pybridge/.agents/skills/nvim-pybridge \
        ~/.gemini/config/skills/nvim-pybridge
```

### Required frontmatter

```markdown
---
name: nvim-pybridge
description: >-
  Workflow guide for interacting with live Neovim buffers via the `nvim-pybridge`
  MCP server or Python library. Use when inspecting or editing unsaved buffers,
  reading visual selections, yanking/reading registers, running Treesitter
  queries, checking LSP diagnostics, viewing buffer diffs, or undoing edits.
---

# Using `nvim-pybridge` with Neovim
...
```

- **`name`**: lowercase, hyphenated unique identifier.
- **`description`**: most important field — state **what** it does and **when** the agent should activate it.

### Reusing for other live-app bridges
Start from [templates/mcp-bridge-skill/SKILL.md](../templates/mcp-bridge-skill/SKILL.md), copy it to `.agents/skills/<your-bridge>/SKILL.md`, and replace the `<placeholders>`.

---

## 3. Configuring the MCP Server (`mcp_config.json`)

MCP servers are registered in:
- **Global:** `~/.gemini/config/mcp_config.json` (available in every project)
- **Plugin:** `plugins/<plugin-name>/mcp_config.json` (active when plugin is enabled)

### Option A: Configure via `agy mcp` CLI (recommended)

```bash
# If installed via `uv tool install git+https://github.com/cjoke/nvim-pybridge.git`:
agy mcp add nvim-pybridge nvim-pybridge-mcp

# Or from a lazy.nvim install / local clone:
agy mcp add nvim-pybridge /home/username/dev/nvim-pybridge/.venv/bin/nvim-pybridge-mcp

# Pin to a fixed socket (e.g. `nvim --listen /tmp/nvim.sock`)
agy mcp add --env NVIM_PYBRIDGE_SOCKET=/tmp/nvim.sock \
  nvim-pybridge /home/username/dev/nvim-pybridge/.venv/bin/nvim-pybridge-mcp

# Run against a private embedded headless Neovim over stdio (no interactive nvim needed)
agy mcp add nvim-pybridge /home/username/dev/nvim-pybridge/.venv/bin/nvim-pybridge-mcp -- --embed

# Inspect / toggle / remove
agy mcp list
agy mcp disable nvim-pybridge
agy mcp enable nvim-pybridge
agy mcp remove nvim-pybridge
```

### Option B: Edit `~/.gemini/config/mcp_config.json` directly

```json
{
  "mcpServers": {
    "nvim-pybridge": {
      "command": "/home/username/dev/nvim-pybridge/.venv/bin/nvim-pybridge-mcp",
      "disabled": false
    }
  }
}
```

### Connection resolution order inside `nvim-pybridge-mcp`
1. `--embed` flag or `NVIM_PYBRIDGE_EMBED=1` → private headless `nvim --embed --headless` over `stdio` pipes.
2. Explicit `--socket` / `NVIM_PYBRIDGE_SOCKET` / `connect_instance(socket)` pin.
3. `$NVIM` environment variable (automatically set inside Neovim's `:terminal`) — probed first, so a stale `$NVIM` from a closed Neovim safely falls through to step 4.
4. Safe auto-discovery of live, user-owned UI Neovim sockets (`/run/user/<uid>/nvim.<pid>.0`, `$XDG_RUNTIME_DIR`, `$TMPDIR`, `/tmp`):
   - **1 live UI Neovim:** connects transparently.
   - **Multiple UI Neovims:** narrows by `cwd`/open buffers; if still ambiguous, refuses to guess and prompts the agent to use `list_instances` + `connect_instance(socket)`.

### Reloading after config or Python edits
Because `nvim-pybridge-mcp` stays running as a stdio child of `agy`'s language server:
- You do **not** need to restart `agy` when opening/closing `nvim`.
- Run `agy server restart` **only** when you change `mcp_config.json` or edit `nvim-pybridge`'s Python source and want the running MCP process to reload it.

---

## 4. Configuring & Using the Python Client (`nvim_pybridge`)

Other Python projects can import `nvim_pybridge` directly without running an MCP server.

### Installing into another Python project

```bash
# Editable local dependency with uv
uv add --editable /home/username/dev/nvim-pybridge

# Or pip
pip install -e /home/username/dev/nvim-pybridge
```

### Four ways to construct `NvimPyBridge`

```python
from nvim_pybridge import NvimPyBridge

# 1. Safe auto-discovery (connects to your running `nvim` automatically)
with NvimPyBridge.auto() as agent:
    editor = agent.active_editor_buffer()  # skips :terminal & floating windows
    print(editor.read_lines(0, 20))

# 2. Explicit RPC socket (`nvim --listen /tmp/nvim.sock`)
with NvimPyBridge.from_socket("/tmp/nvim.sock") as agent:
    print(agent.buffers())

# 3. Embedded headless Neovim over stdio (ideal for CLI scripts & pytest)
with NvimPyBridge.embed() as agent:
    buf = agent.current_buffer
    buf.replace_lines(0, 1, ["hello world"])
    buf.undo_break()
    buf.set_text(0, 6, 0, 11, ["neovim"])  # surgical word edit
    print(buf.read_lines())                # ['hello neovim']

# 4. Wrap an existing pynvim.Nvim inside a Neovim remote plugin
# agent = NvimPyBridge.from_nvim(self.nvim)
```

### Common operations

```python
with NvimPyBridge.auto() as agent:
    buf = agent.active_editor_buffer()

    # In-process search & Treesitter (large buffers never cross RPC)
    matches = buf.search("TODO")
    funcs = buf.treesitter_query("(function_definition name: (identifier) @fn)")

    # Registers, yank & visual selection
    sel = agent.visual_selection()
    buf.yank_lines(0, 5, register="a")
    reg = agent.get_register("a")

    # LSP, diagnostics, quickfix & extmarks
    diags = agent.diagnostics(buf.number)
    hovers = buf.lsp_hover(row=10, col=4)
    defs = buf.lsp_definition(row=10, col=4)
    buf.set_extmark(10, 0, end_col=12, hl_group="Search", virt_text=[[" <- note", "Comment"]])

    # Diff vs. disk & undo/redo
    print(buf.diff_with_disk())
    buf.undo()

    # Escape hatch: direct pynvim / Lua access
    result = agent.exec_lua("return vim.fn.getcwd()")
    raw_nvim = agent.raw
    raw_buf = buf.raw
```

### Two important `pynvim` gotchas to remember
1. **No `bindeval` for Vimscript `vars`:** Reading a dict/list from `agent.raw.vars["my_dict"]` returns a copy. Always reassign the whole container (`d = nvim.vars["x"]; d["k"] = "v"; nvim.vars["x"] = d`), or keep mutable state in Python / a Lua module table. *(Buffers, windows, and tabpages ARE live remote handles, so `buf.set_text(...)` / `buf[i] = ...` mutate Neovim directly.)*
2. **Using `NvimPyBridge` inside `asyncio` apps:** `pynvim` drives its own internal `asyncio` event loop via `run_until_complete`. Never call `NvimPyBridge` directly on a running `asyncio` loop thread — dispatch calls onto a dedicated single-worker `ThreadPoolExecutor(max_workers=1)` (see `_SessionManager` in [src/nvim_pybridge/mcp_server.py](../src/nvim_pybridge/mcp_server.py)).

---

## 5. Configuring Neovim (`lazy.nvim` & `:help nvim-pybridge`)

Adding `nvim-pybridge` as a `lazy.nvim` plugin puts its `doc/` folder on Neovim's `runtimepath` so `:help nvim-pybridge` and `:help nvim-pybridge-tools` work automatically.

### Standard install (from GitHub)

```lua
-- ~/.config/nvim/lua/plugins/nvim-pybridge.lua
return {
  {
    "cjoke/nvim-pybridge",
    build = "uv sync",
  },
}
```

When installed by `lazy.nvim`, the MCP binary is built at:

```text
~/.local/share/nvim/lazy/nvim-pybridge/.venv/bin/nvim-pybridge-mcp
```

### Local dev + GitHub toggle (`IS_DEV`)

If you develop `nvim-pybridge` locally in `~/dev/nvim-pybridge`, you can toggle cleanly between your local checkout and the GitHub release:

```lua
-- ~/.config/nvim/lua/plugins/nvim-pybridge.lua
local IS_DEV = true
local dev_path = vim.fn.expand("~/dev/nvim-pybridge")

return {
  {
    "cjoke/nvim-pybridge",
    dir = IS_DEV and dev_path or nil,
    name = "nvim-pybridge",
    enabled = true,
    build = IS_DEV and nil or "uv sync",
  },
}
```

- **`IS_DEV = true`**: loads directly from `~/dev/nvim-pybridge` and skips rebuilding your dev `.venv`. Because `doc/tags` is gitignored and `lazy.nvim` skips install hooks for local `dir` plugins, run `:helptags ~/dev/nvim-pybridge/doc` (or `:Lazy sync`) once so `:help nvim-pybridge` resolves.
- **`IS_DEV = false`**: clones `cjoke/nvim-pybridge` from GitHub, runs `uv sync`, and generates `:helptags` automatically on install and `:Lazy update`.

### Verifying your Neovim setup

Run `:checkhealth nvim-pybridge` inside Neovim to check:
- Neovim version (`>= 0.10`) and active RPC socket (`v:servername`)
- Vimdoc helptags (`doc/tags`)
- `uv`, `nvim-pybridge-mcp` binary path, and `.venv` Python dependencies (`pynvim`, `mcp`)
