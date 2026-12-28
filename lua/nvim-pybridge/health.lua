local M = {}

local health = vim.health

---@param cmd string[]
---@return boolean ok, string output
local function run_cmd(cmd)
  if vim.system then
    local res = vim.system(cmd, { text = true }):wait(3000)
    local out = vim.trim((res.stdout or "") ~= "" and res.stdout or (res.stderr or ""))
    return res.code == 0, out
  end
  local out = vim.trim(vim.fn.system(cmd))
  return vim.v.shell_error == 0, out
end

---@return string|nil
local function plugin_root()
  local src = debug.getinfo(1, "S").source
  if type(src) ~= "string" or not vim.startswith(src, "@") then
    return nil
  end
  local file = vim.fs.normalize(src:sub(2))
  -- <root>/lua/nvim-pybridge/health.lua -> <root>
  return vim.fs.dirname(vim.fs.dirname(vim.fs.dirname(file)))
end

function M.check()
  health.start("nvim-pybridge")

  -- 1. Neovim version
  local v = vim.version()
  local ver_str = string.format("%d.%d.%d", v.major, v.minor, v.patch)
  if vim.fn.has("nvim-0.10") == 1 then
    health.ok("Neovim " .. ver_str .. " (>= 0.10)")
  else
    health.error("Neovim " .. ver_str .. " is too old (requires >= 0.10)")
  end

  -- 2. RPC server socket (used by auto-discovery)
  local servername = vim.v.servername
  if type(servername) == "string" and servername ~= "" then
    health.ok("Neovim RPC socket: " .. servername)
  else
    health.warn("`v:servername` is empty; auto-discovery will not see this Neovim instance")
  end

  -- 3. Plugin root & vimdoc helptags
  local root = plugin_root()
  if root then
    health.info("Plugin root: " .. root)
    local doc_dir = root .. "/doc"
    local doc_file = doc_dir .. "/nvim-pybridge.txt"
    local tags_file = doc_dir .. "/tags"
    if vim.fn.filereadable(doc_file) == 1 then
      if vim.fn.filereadable(tags_file) == 1 then
        health.ok("Vimdoc helptags found — try :help nvim-pybridge")
      else
        health.warn("Vimdoc helptags missing (`doc/tags`)", {
          "Run `:helptags " .. doc_dir .. "` (or `:Lazy sync`) to enable :help nvim-pybridge.",
        })
      end
    end
  end

  -- 4. uv toolchain
  if vim.fn.executable("uv") == 1 then
    local ok, out = run_cmd({ "uv", "--version" })
    health.ok(ok and out ~= "" and out or "`uv` found on PATH")
  else
    health.warn("`uv` not found on PATH", {
      "Install uv (https://docs.astral.sh/uv/) or build `.venv` manually with `pip install -e .`.",
    })
  end

  -- 5. MCP server binary (`nvim-pybridge-mcp`)
  local is_win = vim.fn.has("win32") == 1
  local venv_bin = is_win and "/.venv/Scripts/" or "/.venv/bin/"
  local mcp_exe = is_win and "nvim-pybridge-mcp.exe" or "nvim-pybridge-mcp"
  local py_exe = is_win and "python.exe" or "python"

  local local_mcp = root and (root .. venv_bin .. mcp_exe) or nil
  local path_mcp = vim.fn.exepath("nvim-pybridge-mcp")
  local has_local = local_mcp ~= nil and vim.fn.executable(local_mcp) == 1
  local has_path = type(path_mcp) == "string" and path_mcp ~= ""

  if has_local then
    health.ok("Local MCP server binary: " .. local_mcp)
  end
  if has_path and path_mcp ~= local_mcp then
    health.ok("Global MCP server binary on PATH: " .. path_mcp)
  end
  if not has_local and not has_path then
    local advice = {}
    if root then
      table.insert(advice, "Run `uv sync` in " .. root .. " (or `:Lazy build nvim-pybridge`).")
    end
    table.insert(advice, "Or install globally: `uv tool install git+https://github.com/cjoke/nvim-pybridge.git`.")
    health.warn("`nvim-pybridge-mcp` binary not found", advice)
  end

  -- 6. Verify Python package & dependencies in local .venv (if present)
  local local_python = root and (root .. venv_bin .. py_exe) or nil
  if local_python and vim.fn.executable(local_python) == 1 then
    local ok, out = run_cmd({
      local_python,
      "-c",
      "import sys, importlib.metadata as m; "
        .. "print(f'Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}, "
        .. 'nvim-pybridge {m.version("nvim-pybridge")}, '
        .. 'pynvim {m.version("pynvim")}, '
        .. 'mcp {m.version("mcp")}\')',
    })
    if ok and out ~= "" then
      health.ok(out)
    else
      health.error("Local `.venv` failed to verify `nvim-pybridge` dependencies", {
        out ~= "" and out or ("Re-run `uv sync` in " .. root),
      })
    end
  end
end

return M
