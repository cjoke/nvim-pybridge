"""Core NvimPyBridge client wrapping pynvim for socket, embedded, or plugin use."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Sequence

import pynvim
from pynvim.api import Nvim

from nvim_pybridge.buffers import BufferHandle, BufferInfo
from nvim_pybridge.discovery import resolve_socket


_LUA_GET_DIAGNOSTICS = """
local bufnr = ...
if bufnr == vim.NIL then bufnr = nil end
local items = vim.diagnostic.get(bufnr)
local out = {}
for _, d in ipairs(items) do
  out[#out + 1] = {
    bufnr = d.bufnr,
    lnum = d.lnum,
    end_lnum = d.end_lnum,
    col = d.col,
    end_col = d.end_col,
    severity = d.severity,
    message = d.message,
    source = d.source,
    code = d.code,
  }
end
return out
"""

_LUA_GET_REGISTER = """
local reg = ...
local lines = vim.fn.getreg(reg, 1, true)
local text = vim.fn.getreg(reg)
local regtype = vim.fn.getregtype(reg)
return {
  name = reg,
  regtype = regtype,
  lines = lines,
  text = text,
}
"""

_LUA_SET_REGISTER = """
local reg, value, regtype = ...
if regtype ~= nil and regtype ~= vim.NIL and regtype ~= "" then
  vim.fn.setreg(reg, value, regtype)
else
  vim.fn.setreg(reg, value)
end
"""

_LUA_VISUAL_SELECTION = """
local mode = vim.fn.mode(1)
local first = mode:sub(1, 1)
local active = (first == "v" or first == "V" or first == "\\22")
local pos1, pos2, vmode

if active then
  pos1 = vim.fn.getpos("v")
  pos2 = vim.fn.getpos(".")
  vmode = first
else
  pos1 = vim.fn.getpos("'<")
  pos2 = vim.fn.getpos("'>")
  vmode = vim.fn.visualmode()
  if pos1[2] == 0 or pos2[2] == 0 then
    return nil
  end
  if vmode == nil or vmode == "" then
    vmode = "v"
  end
end

if pos1[2] > pos2[2] or (pos1[2] == pos2[2] and pos1[3] > pos2[3]) then
  pos1, pos2 = pos2, pos1
end

local lines = vim.fn.getregion(pos1, pos2, { type = vmode })
local bufnr = vim.api.nvim_get_current_buf()
local mode_label = vmode == "\\22" and "<C-v>" or vmode
return {
  buffer_number = bufnr,
  buffer_name = vim.api.nvim_buf_get_name(bufnr),
  mode = mode_label,
  active = active,
  start_row = pos1[2] - 1,
  start_col = math.max(0, pos1[3] - 1),
  end_row = pos2[2] - 1,
  end_col = math.max(0, pos2[3] - 1),
  lines = lines,
  text = table.concat(lines, "\\n"),
}
"""

_LUA_DIFF_BUFFERS = """
local bufnr_a, bufnr_b, ctxlen = ...
local a_lines = vim.api.nvim_buf_get_lines(bufnr_a, 0, -1, false)
local b_lines = vim.api.nvim_buf_get_lines(bufnr_b, 0, -1, false)
local a_text = table.concat(a_lines, "\\n")
if #a_lines > 0 then a_text = a_text .. "\\n" end
local b_text = table.concat(b_lines, "\\n")
if #b_lines > 0 then b_text = b_text .. "\\n" end
return vim.diff(a_text, b_text, {
  result_type = "unified",
  ctxlen = ctxlen,
})
"""

_LUA_LIST_WINDOWS = """
local all_tabpages = ...
local cur_win = vim.api.nvim_get_current_win()
local wins = all_tabpages and vim.api.nvim_list_wins() or vim.api.nvim_tabpage_list_wins(0)
local out = {}
for _, w in ipairs(wins) do
  local b = vim.api.nvim_win_get_buf(w)
  local cfg = vim.api.nvim_win_get_config(w)
  local pos = vim.api.nvim_win_get_cursor(w)
  local row = pos[1] - 1
  local lines = vim.api.nvim_buf_get_lines(b, row, row + 1, false)
  out[#out + 1] = {
    window_id = w,
    buffer_number = b,
    buffer_name = vim.api.nvim_buf_get_name(b),
    buftype = vim.bo[b].buftype or "",
    filetype = vim.bo[b].filetype or "",
    row = row,
    col = pos[2],
    line = lines[1] or "",
    is_current = (w == cur_win),
    is_floating = (cfg.relative ~= nil and cfg.relative ~= ""),
  }
end
return out
"""

_LUA_ACTIVE_EDITOR_WINDOW = """
local exclude_names = ...
local excluded = {}
if type(exclude_names) == "table" then
  for _, name in ipairs(exclude_names) do
    if type(name) == "string" and name ~= "" then
      excluded[name] = true
    end
  end
end

local function is_excluded_buf(b)
  local bname = vim.api.nvim_buf_get_name(b) or ""
  if bname == "" then
    return false
  end
  if excluded[bname] then
    return true
  end
  local base = vim.fn.fnamemodify(bname, ":t")
  return excluded[base] == true
end

local function win_info(w, cur_win)
  local b = vim.api.nvim_win_get_buf(w)
  local cfg = vim.api.nvim_win_get_config(w)
  local pos = vim.api.nvim_win_get_cursor(w)
  local row = pos[1] - 1
  local lines = vim.api.nvim_buf_get_lines(b, row, row + 1, false)
  return {
    window_id = w,
    buffer_number = b,
    buffer_name = vim.api.nvim_buf_get_name(b),
    buftype = vim.bo[b].buftype or "",
    filetype = vim.bo[b].filetype or "",
    row = row,
    col = pos[2],
    line = lines[1] or "",
    is_current = (w == cur_win),
    is_floating = (cfg.relative ~= nil and cfg.relative ~= ""),
  }
end

local function is_editor_win(w)
  if not vim.api.nvim_win_is_valid(w) then
    return false
  end
  local cfg = vim.api.nvim_win_get_config(w)
  if cfg.relative ~= nil and cfg.relative ~= "" then
    return false
  end
  local b = vim.api.nvim_win_get_buf(w)
  if (vim.bo[b].buftype or "") ~= "" then
    return false
  end
  return not is_excluded_buf(b)
end

local cur_win = vim.api.nvim_get_current_win()
if is_editor_win(cur_win) then
  return win_info(cur_win, cur_win)
end

-- Prefer the window the user jumped from (e.g. before entering :terminal)
local prev_nr = vim.fn.winnr("#")
if prev_nr > 0 then
  local prev_win = vim.fn.win_getid(prev_nr)
  if is_editor_win(prev_win) then
    return win_info(prev_win, cur_win)
  end
end

-- Otherwise pick the first non-floating normal buffer window in the current tabpage
for _, w in ipairs(vim.api.nvim_tabpage_list_wins(0)) do
  if is_editor_win(w) then
    return win_info(w, cur_win)
  end
end

-- Fallback to current window if no normal editor window exists
return win_info(cur_win, cur_win)
"""


_LUA_OPEN_BUFFER = """
local target_path, target_win_id, reuse_editor_window, exclude_names, focus = ...
if target_win_id == vim.NIL then target_win_id = nil end

local excluded = {}
if type(exclude_names) == "table" then
  for _, name in ipairs(exclude_names) do
    if type(name) == "string" and name ~= "" then
      excluded[name] = true
    end
  end
end

local function is_excluded_buf(b)
  local bname = vim.api.nvim_buf_get_name(b) or ""
  if bname == "" then
    return false
  end
  if excluded[bname] then
    return true
  end
  local base = vim.fn.fnamemodify(bname, ":t")
  return excluded[base] == true
end

local function is_editor_win(w)
  if not vim.api.nvim_win_is_valid(w) then
    return false
  end
  local cfg = vim.api.nvim_win_get_config(w)
  if cfg.relative ~= nil and cfg.relative ~= "" then
    return false
  end
  local b = vim.api.nvim_win_get_buf(w)
  if (vim.bo[b].buftype or "") ~= "" then
    return false
  end
  return not is_excluded_buf(b)
end

local function pick_editor_win()
  if target_win_id ~= nil and vim.api.nvim_win_is_valid(target_win_id) then
    return target_win_id
  end
  if not reuse_editor_window then
    return nil
  end
  local cur_win = vim.api.nvim_get_current_win()
  if is_editor_win(cur_win) then
    return cur_win
  end
  local prev_nr = vim.fn.winnr("#")
  if prev_nr > 0 then
    local prev_win = vim.fn.win_getid(prev_nr)
    if is_editor_win(prev_win) then
      return prev_win
    end
  end
  for _, w in ipairs(vim.api.nvim_tabpage_list_wins(0)) do
    if is_editor_win(w) then
      return w
    end
  end
  return nil
end

local norm_target = vim.fn.fnamemodify(target_path, ":p")
local bufnr = nil
for _, b in ipairs(vim.api.nvim_list_bufs()) do
  if vim.api.nvim_buf_is_valid(b) then
    local bname = vim.api.nvim_buf_get_name(b)
    if bname ~= "" and vim.fn.fnamemodify(bname, ":p") == norm_target then
      bufnr = b
      break
    end
  end
end

local created = false
if bufnr == nil then
  bufnr = vim.fn.bufadd(target_path)
  vim.bo[bufnr].buflisted = true
  vim.fn.bufload(bufnr)
  created = true
else
  vim.bo[bufnr].buflisted = true
  if not vim.api.nvim_buf_is_loaded(bufnr) then
    vim.fn.bufload(bufnr)
  end
end

-- Check if already displayed in a window on the current tabpage
local shown_win = nil
for _, w in ipairs(vim.api.nvim_tabpage_list_wins(0)) do
  if vim.api.nvim_win_is_valid(w) and vim.api.nvim_win_get_buf(w) == bufnr then
    shown_win = w
    break
  end
end

if shown_win ~= nil then
  if focus then
    vim.api.nvim_set_current_win(shown_win)
  end
else
  local win = pick_editor_win()
  if win ~= nil then
    vim.api.nvim_win_set_buf(win, bufnr)
    if focus then
      vim.api.nvim_set_current_win(win)
    end
  else
    vim.cmd("vsplit")
    local new_win = vim.api.nvim_get_current_win()
    vim.api.nvim_win_set_buf(new_win, bufnr)
    if not focus then
      -- keep focus only if requested; vsplit already focuses new_win
    end
  end
end

if created or (vim.bo[bufnr].filetype or "") == "" then
  vim.api.nvim_buf_call(bufnr, function()
    vim.cmd("silent! filetype detect")
  end)
end

return bufnr
"""


_LUA_GET_QUICKFIX = """
local qf = vim.fn.getqflist({ items = 0, title = 0 })
local out = {}
for _, item in ipairs(qf.items or {}) do
  local fname = ""
  if item.bufnr and item.bufnr > 0 and vim.api.nvim_buf_is_valid(item.bufnr) then
    fname = vim.api.nvim_buf_get_name(item.bufnr)
  end
  out[#out + 1] = {
    bufnr = item.bufnr or 0,
    filename = fname,
    lnum = item.lnum or 0,
    col = item.col or 0,
    text = item.text or "",
    type = item.type or "",
  }
end
return { title = qf.title or "", items = out }
"""

_LUA_SET_QUICKFIX = """
local items, title, action = ...
vim.fn.setqflist({}, action, { title = title, items = items })
return #vim.fn.getqflist()
"""

_LUA_APPLY_EDITS = """
local edits = ...
if type(edits) ~= "table" or #edits == 0 then
  error("`edits` must be a non-empty list of buffer edits.")
end

-- Phase 1: Validate EVERY edit across EVERY buffer before mutating anything!
local by_buf = {}
local buf_order = {}
for i, ed in ipairs(edits) do
  local bufnr = ed.bufnr
  if not vim.api.nvim_buf_is_valid(bufnr) or not vim.api.nvim_buf_is_loaded(bufnr) then
    error("Edit #" .. tostring(i) .. ": buffer " .. tostring(bufnr) .. " is not valid or loaded.")
  end
  if not vim.bo[bufnr].modifiable then
    error("Edit #" .. tostring(i) .. ": buffer " .. tostring(bufnr) .. " is not modifiable.")
  end
  local line_count = vim.api.nvim_buf_line_count(bufnr)
  local sr = ed.start_row
  local er = ed.end_row
  if type(sr) ~= "number" or type(er) ~= "number" or sr < 0 or er < sr then
    error("Edit #" .. tostring(i) .. ": invalid row range (" .. tostring(sr) .. ", " .. tostring(er) .. ").")
  end
  if ed.kind == "lines" then
    if er > line_count then
      error("Edit #" .. tostring(i) .. ": end_row " .. tostring(er) .. " exceeds line_count " .. tostring(line_count) .. ".")
    end
  elseif ed.kind == "text" then
    if er >= line_count then
      error("Edit #" .. tostring(i) .. ": end_row " .. tostring(er) .. " out of range for line_count " .. tostring(line_count) .. ".")
    end
    local sline = vim.api.nvim_buf_get_lines(bufnr, sr, sr + 1, false)[1] or ""
    local eline = vim.api.nvim_buf_get_lines(bufnr, er, er + 1, false)[1] or ""
    local sc = ed.start_col
    local ec = ed.end_col
    if type(sc) ~= "number" or type(ec) ~= "number" or sc < 0 or ec < 0 then
      error("Edit #" .. tostring(i) .. ": invalid column coordinates.")
    end
    if sc > #sline or ec > #eline then
      error("Edit #" .. tostring(i) .. ": byte column out of bounds for line length.")
    end
    if sr == er and ec < sc then
      error("Edit #" .. tostring(i) .. ": end_col < start_col on same row.")
    end
  else
    error("Edit #" .. tostring(i) .. ": unsupported edit kind '" .. tostring(ed.kind) .. "'.")
  end

  if by_buf[bufnr] == nil then
    by_buf[bufnr] = {}
    buf_order[#buf_order + 1] = bufnr
  end
  local bucket = by_buf[bufnr]
  bucket[#bucket + 1] = { idx = i, ed = ed }
end

-- Check for overlapping ranges within the same buffer before applying
for _, bufnr in ipairs(buf_order) do
  local bucket = by_buf[bufnr]
  table.sort(bucket, function(a, b)
    if a.ed.start_row ~= b.ed.start_row then
      return a.ed.start_row < b.ed.start_row
    end
    return (a.ed.start_col or 0) < (b.ed.start_col or 0)
  end)
  for k = 2, #bucket do
    local prev = bucket[k - 1].ed
    local curr = bucket[k].ed
    if prev.kind == "lines" then
      if curr.start_row < prev.end_row then
        error("Overlapping edits in buffer " .. tostring(bufnr) .. " around row " .. tostring(curr.start_row) .. ".")
      end
    else
      if curr.start_row < prev.end_row or (curr.start_row == prev.end_row and (curr.start_col or 0) < (prev.end_col or 0)) then
        error("Overlapping edits in buffer " .. tostring(bufnr) .. " around row " .. tostring(curr.start_row) .. ".")
      end
    end
  end
end

-- Phase 2: Atomic apply! Undo-break once per buffer, then apply in reverse order
-- so earlier line count shifts never invalidate coordinates within the same buffer.
local results = {}
for _, bufnr in ipairs(buf_order) do
  vim.api.nvim_buf_call(bufnr, function()
    vim.cmd("let &undolevels = &undolevels")
  end)
  local bucket = by_buf[bufnr]
  local min_row = nil
  local max_row = 0
  for k = #bucket, 1, -1 do
    local ed = bucket[k].ed
    local rep = ed.replacement or {}
    if ed.kind == "lines" then
      vim.api.nvim_buf_set_lines(bufnr, ed.start_row, ed.end_row, false, rep)
    else
      vim.api.nvim_buf_set_text(bufnr, ed.start_row, ed.start_col, ed.end_row, ed.end_col, rep)
    end
    if min_row == nil or ed.start_row < min_row then
      min_row = ed.start_row
    end
    local touched_end = ed.start_row + math.max(0, #rep - 1)
    if touched_end > max_row then
      max_row = touched_end
    end
  end
  local new_lc = vim.api.nvim_buf_line_count(bufnr)
  results[#results + 1] = {
    buffer = bufnr,
    name = vim.api.nvim_buf_get_name(bufnr),
    modified = vim.bo[bufnr].modified == true,
    line_count = new_lc,
    edits_applied = #bucket,
    mark_start_row = math.min(min_row or 0, math.max(0, new_lc - 1)),
    mark_end_row = math.min(max_row, math.max(0, new_lc - 1)),
  }
end

return results
"""

@dataclass(frozen=True)
class CursorContext:
    """Snapshot of the active window cursor and current line."""

    buffer_number: int
    buffer_name: str
    row: int
    col: int
    line: str

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return asdict(self)


@dataclass(frozen=True)
class WindowInfo:
    """Metadata and cursor snapshot for a visible Neovim window."""

    window_id: int
    buffer_number: int
    buffer_name: str
    buftype: str
    filetype: str
    row: int
    col: int
    line: str
    is_current: bool
    is_floating: bool

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return asdict(self)


@dataclass(frozen=True)
class QuickfixItem:
    """A single entry from Neovim's quickfix list."""

    bufnr: int
    filename: str
    lnum: int
    col: int
    text: str
    type: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return asdict(self)


@dataclass(frozen=True)
class RegisterContent:
    """Contents and type of a Neovim register."""

    name: str
    regtype: str
    lines: list[str]
    text: str

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return asdict(self)


@dataclass(frozen=True)
class VisualSelection:
    """Active or last visual selection in the current Neovim buffer."""

    buffer_number: int
    buffer_name: str
    mode: str
    active: bool
    start_row: int
    start_col: int
    end_row: int
    end_col: int
    lines: list[str]
    text: str

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return asdict(self)


class NvimPyBridge:
    """High-level Python client for interacting with Neovim via pynvim.

    Can attach to an existing Neovim RPC socket, spawn an embedded headless
    Neovim child process, or wrap an existing `pynvim.Nvim` instance.
    """

    def __init__(
        self,
        nvim: Nvim,
        *,
        owns_session: bool = True,
        socket_path: str | None = None,
        is_embedded: bool = False,
    ) -> None:
        self._nvim = nvim
        self._owns_session = owns_session
        self._socket_path = socket_path
        self._is_embedded = is_embedded
        self._closed = False

    @classmethod
    def from_socket(cls, path: str | None = None) -> NvimPyBridge:
        """Attach to a running Neovim server socket.

        Resolves socket path in order: explicit `path`, `NVIM_PYBRIDGE_SOCKET`, `NVIM`.
        """
        socket_path = path or os.environ.get("NVIM_PYBRIDGE_SOCKET") or os.environ.get("NVIM")
        if not socket_path:
            raise ValueError(
                "No Neovim socket path provided. Pass `path` or set NVIM_PYBRIDGE_SOCKET / NVIM "
                "(e.g. start Neovim with `nvim --listen /tmp/nvim.sock`), or use `NvimPyBridge.auto()`."
            )
        nvim = pynvim.attach("socket", path=socket_path)
        return cls(nvim, owns_session=True, socket_path=socket_path)

    @classmethod
    def auto(
        cls,
        *,
        socket_path: str | None = None,
        cwd: str | None = None,
        search_dirs: Sequence[str | Path] | None = None,
        allow_headless: bool = False,
    ) -> NvimPyBridge:
        """Connect to a Neovim instance using explicit env/arg or safe auto-discovery."""
        resolved = resolve_socket(
            socket_path=socket_path,
            cwd=cwd,
            search_dirs=search_dirs,
            allow_headless=allow_headless,
        )
        return cls.from_socket(resolved)

    @classmethod
    def embed(
        cls,
        *,
        nvim_bin: str = "nvim",
        clean: bool = True,
        extra_args: Sequence[str] = (),
    ) -> NvimPyBridge:
        """Spawn and attach to an embedded headless Neovim instance."""
        argv = [nvim_bin, "--embed", "--headless"]
        if clean:
            argv.extend(["-u", "NONE", "--noplugin", "-n", "-i", "NONE"])
        argv.extend(extra_args)
        nvim = pynvim.attach("child", argv=argv)
        return cls(nvim, owns_session=True, is_embedded=True)

    @classmethod
    def from_nvim(cls, nvim: Nvim) -> NvimPyBridge:
        """Wrap an existing `pynvim.Nvim` session (e.g. inside a remote plugin)."""
        return cls(nvim, owns_session=False)

    @property
    def raw(self) -> Nvim:
        """Underlying `pynvim.Nvim` object for direct low-level API access."""
        return self._nvim

    @property
    def socket_path(self) -> str | None:
        """Socket path this client is connected to, or `None` for embedded/wrapped sessions."""
        return self._socket_path

    @property
    def current_buffer(self) -> BufferHandle:
        """Return a handle to the currently active buffer."""
        return BufferHandle(self._nvim, self._nvim.current.buffer)

    def buffers(self, *, listed_only: bool = True) -> list[BufferInfo]:
        """List open buffers in Neovim."""
        results: list[BufferInfo] = []
        for buf in self._nvim.buffers:
            handle = BufferHandle(self._nvim, buf)
            info = handle.info()
            if listed_only and not info.listed:
                continue
            results.append(info)
        return results

    def buffer(self, ref: int | str | None = None) -> BufferHandle:
        """Resolve a buffer by handle number, file path/suffix, or `None` (current)."""
        if ref is None:
            return self.current_buffer

        if isinstance(ref, int):
            for buf in self._nvim.buffers:
                if buf.number == ref:
                    return BufferHandle(self._nvim, buf)
            raise KeyError(f"Buffer number {ref} not found")

        target_resolved = str(Path(ref).expanduser().resolve())
        matches: list[BufferHandle] = []
        for buf in self._nvim.buffers:
            buf_name = str(buf.name)
            if not buf_name:
                continue
            if buf_name == ref or buf_name == target_resolved:
                return BufferHandle(self._nvim, buf)
            if buf_name.endswith(ref):
                matches.append(BufferHandle(self._nvim, buf))

        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            names = [m.name for m in matches]
            raise ValueError(f"Ambiguous buffer name {ref!r}; matches: {names}")
        raise KeyError(f"Buffer matching {ref!r} not found")

    def _resolve_nvim_path(self, path: str, base_dir: str | None = None) -> str:
        """Resolve `path` relative to `base_dir` or Neovim's `getcwd()` (not Python CWD)."""
        raw_path = str(path or "").strip()
        if not raw_path:
            raise ValueError("`path` must be a non-empty filename or path.")
        expanded = Path(raw_path).expanduser()
        if expanded.is_absolute():
            return str(expanded.resolve(strict=False))
        root = base_dir
        if not root:
            try:
                cwd = self._nvim.call("getcwd")
                if isinstance(cwd, str) and cwd.strip():
                    root = cwd.strip()
            except Exception:
                root = None
        base = Path(root).expanduser() if root else Path.cwd()
        return str((base / expanded).resolve(strict=False))

    def open_file(self, path: str) -> BufferHandle:
        """Open a file in Neovim and return its BufferHandle."""
        resolved = self._resolve_nvim_path(path)
        self._nvim.api.cmd({"cmd": "edit", "args": [resolved]}, {})
        return self.current_buffer

    def open_buffer(
        self,
        path: str,
        *,
        content: str | Sequence[str] | None = None,
        base_dir: str | None = None,
        window_id: int | None = None,
        reuse_editor_window: bool = True,
        exclude_buffers: Sequence[str] | None = None,
        focus: bool = True,
    ) -> BufferHandle:
        """Open an existing file or create a new named buffer without auto-saving.

        Resolves relative paths against `base_dir` or Neovim's `getcwd()`, uses
        `bufadd`/`bufload`/`win_set_buf` (safe even when the current buffer has
        unsaved edits, avoiding E37), triggers `filetype detect`, and optionally
        populates `content` with a fresh undo block.
        """
        resolved = self._resolve_nvim_path(path, base_dir=base_dir)
        exclude_list = list(exclude_buffers) if exclude_buffers else []
        bufnr = int(
            self._nvim.exec_lua(
                _LUA_OPEN_BUFFER,
                resolved,
                window_id,
                reuse_editor_window,
                exclude_list,
                focus,
            )
        )
        handle = self.buffer(bufnr)
        if content is not None:
            new_lines = (
                content.splitlines()
                if isinstance(content, str)
                else [str(line) for line in content]
            )
            handle.undo_break()
            handle.replace_lines(0, -1, new_lines)
        return handle

    def cursor(self) -> CursorContext:
        """Return the active window cursor position (0-based row and byte col)."""
        win = self._nvim.current.window
        buf = self.current_buffer
        row_1based, col = win.cursor
        row = row_1based - 1
        lines = buf.read_lines(row, row + 1)
        return CursorContext(
            buffer_number=buf.number,
            buffer_name=buf.name,
            row=row,
            col=col,
            line=lines[0] if lines else "",
        )

    def windows(self, *, all_tabpages: bool = False) -> list[WindowInfo]:
        """List visible Neovim windows in the current tabpage (or all tabpages)."""
        rows = self._nvim.exec_lua(_LUA_LIST_WINDOWS, all_tabpages)
        return [WindowInfo(**item) for item in rows]

    def active_editor_window(
        self, *, exclude_buffers: Sequence[str] | None = None
    ) -> WindowInfo:
        """Return the active normal editor window, skipping `:terminal`, floating, and excluded windows.

        If focus is currently in a `:terminal`, quickfix, floating, or excluded window, resolves
        the previous window (`winnr('#')`) or the first non-floating normal buffer
        window in the current tabpage.
        """
        exclude_list = list(exclude_buffers) if exclude_buffers else []
        data = self._nvim.exec_lua(_LUA_ACTIVE_EDITOR_WINDOW, exclude_list)
        return WindowInfo(**data)

    def active_editor_buffer(
        self, *, exclude_buffers: Sequence[str] | None = None
    ) -> BufferHandle:
        """Return a BufferHandle for `active_editor_window()`."""
        return self.buffer(
            self.active_editor_window(exclude_buffers=exclude_buffers).buffer_number
        )

    def visual_selection(self) -> VisualSelection | None:
        """Return the active visual selection, or last visual selection (`'<`..`'>`).

        Returns `None` if no visual selection has been made in the current buffer.
        """
        data = self._nvim.exec_lua(_LUA_VISUAL_SELECTION)
        if data is None:
            return None
        return VisualSelection(**data)

    def get_register(self, register: str = '"') -> RegisterContent:
        """Read a Neovim register (default unnamed `\"`, or `+`, `*`, `0`-`9`, `a`-`z`)."""
        data = self._nvim.exec_lua(_LUA_GET_REGISTER, register)
        return RegisterContent(**data)

    def set_register(
        self,
        register: str,
        value: str | Sequence[str],
        *,
        regtype: str | None = None,
    ) -> None:
        """Write text or lines into a Neovim register."""
        payload: str | list[str] = value if isinstance(value, str) else list(value)
        self._nvim.exec_lua(_LUA_SET_REGISTER, register, payload, regtype)

    def diff_buffers(
        self,
        buf_a: int | str,
        buf_b: int | str,
        *,
        context: int = 3,
    ) -> str:
        """Compute unified diff between two open buffers in-process via `vim.diff`."""
        handle_a = self.buffer(buf_a)
        handle_b = self.buffer(buf_b)
        return str(
            self._nvim.exec_lua(_LUA_DIFF_BUFFERS, handle_a.number, handle_b.number, context)
        )

    def diagnostics(self, buf: int | str | None = None) -> list[dict[str, Any]]:
        """Return Neovim LSP/diagnostic entries (all buffers if `buf is None`)."""
        bufnr = None if buf is None else self.buffer(buf).number
        result = self._nvim.exec_lua(_LUA_GET_DIAGNOSTICS, bufnr)
        return list(result)

    def get_quickfix(self) -> dict[str, Any]:
        """Return Neovim's quickfix title and list of `QuickfixItem` entries."""
        data = self._nvim.exec_lua(_LUA_GET_QUICKFIX)
        return {
            "title": str(data.get("title", "")),
            "items": [QuickfixItem(**item) for item in data.get("items", [])],
        }

    def set_quickfix(
        self,
        items: Sequence[dict[str, Any]],
        *,
        title: str = "nvim-pybridge",
        action: str = "r",
    ) -> int:
        """Populate Neovim's quickfix list (`action`: `'r'` replace, `'a'` append, `' '` new)."""
        count = self._nvim.exec_lua(_LUA_SET_QUICKFIX, list(items), title, action)
        return int(count)

    def apply_edits(self, edits: Sequence[dict[str, Any]]) -> dict[str, Any]:
        """Validate and apply a batch of edits across one or more buffers atomically in memory.

        Each edit dict specifies:
        - `buffer`: optional buffer number or path/suffix (defaults to current buffer)
        - `start_row`, `end_row`: 0-based rows (`[start_row, end_row)` for `lines`,
          inclusive for `text`)
        - Either `lines: list[str]` (linewise replace via `nvim_buf_set_lines`)
          OR `replacement: list[str]` with `start_col: int` and `end_col: int`
          (byte-exact replace via `nvim_buf_set_text`).

        Phase 1 resolves all buffers and validates every range (and non-overlap) before
        mutating any buffer. Phase 2 creates one undo block per touched buffer and applies
        edits bottom-up in a single Lua call — never auto-saving to disk.
        """
        if not edits:
            raise ValueError("`edits` must be a non-empty sequence of edit dicts.")

        normalized: list[dict[str, Any]] = []
        for idx, raw in enumerate(edits, start=1):
            if not isinstance(raw, dict):
                raise ValueError(f"Edit #{idx} must be a dict.")
            handle = self.buffer(raw.get("buffer"))
            start_row = raw.get("start_row")
            end_row = raw.get("end_row")
            if not isinstance(start_row, int) or not isinstance(end_row, int):
                raise ValueError(
                    f"Edit #{idx} requires integer `start_row` and `end_row`."
                )

            if "start_col" in raw or "end_col" in raw:
                start_col = raw.get("start_col")
                end_col = raw.get("end_col")
                rep = raw.get("replacement", raw.get("lines"))
                if (
                    not isinstance(start_col, int)
                    or not isinstance(end_col, int)
                    or not isinstance(rep, list)
                ):
                    raise ValueError(
                        f"Edit #{idx} text edit requires integer `start_col`, `end_col`, "
                        "and list `replacement`/`lines`."
                    )
                normalized.append(
                    {
                        "bufnr": handle.number,
                        "kind": "text",
                        "start_row": start_row,
                        "start_col": start_col,
                        "end_row": end_row,
                        "end_col": end_col,
                        "replacement": [str(x) for x in rep],
                    }
                )
            else:
                lines = raw.get("lines", raw.get("replacement"))
                if not isinstance(lines, list):
                    raise ValueError(
                        f"Edit #{idx} line edit requires `lines` as a list of strings."
                    )
                normalized.append(
                    {
                        "bufnr": handle.number,
                        "kind": "lines",
                        "start_row": start_row,
                        "end_row": end_row,
                        "replacement": [str(x) for x in lines],
                    }
                )

        buf_summaries = list(self._nvim.exec_lua(_LUA_APPLY_EDITS, normalized))
        enriched: list[dict[str, Any]] = []
        for summary in buf_summaries:
            item = dict(summary)
            try:
                item["diff"] = self.buffer(int(item["buffer"])).diff_with_disk()
            except Exception:
                item["diff"] = ""
            enriched.append(item)

        return {
            "applied": True,
            "edit_count": len(normalized),
            "buffer_count": len(enriched),
            "buffers": enriched,
            "saved": False,
        }

    def exec_lua(self, code: str, *args: Any) -> Any:
        """Execute a Lua chunk inside Neovim and return its result."""
        return self._nvim.exec_lua(code, *args)

    def command(self, cmd: str) -> None:
        """Execute a Vim Ex command."""
        self._nvim.command(cmd)

    def eval(self, expr: str) -> Any:
        """Evaluate a Vimscript expression."""
        return self._nvim.eval(expr)

    def close(self) -> None:
        """Close the underlying pynvim session if owned by this client."""
        if not self._closed and self._owns_session:
            self._closed = True
            if self._is_embedded:
                try:
                    self._nvim.command("qa!")
                except Exception:
                    pass
            self._nvim.close()

    def __enter__(self) -> NvimPyBridge:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()
