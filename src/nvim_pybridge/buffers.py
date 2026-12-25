"""High-level buffer abstractions over pynvim."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Sequence

from pynvim.api import Buffer, Nvim


_LUA_SEARCH_BUFFER = """
local bufnr, pattern, max_matches = ...
local lines = vim.api.nvim_buf_get_lines(bufnr, 0, -1, false)
local matches = {}
for idx, line in ipairs(lines) do
  local start_col = string.find(line, pattern, 1, true)
  if start_col ~= nil then
    matches[#matches + 1] = {
      row = idx - 1,
      col = start_col - 1,
      line = line,
    }
    if #matches >= max_matches then
      break
    end
  end
end
return matches
"""

_LUA_YANK_LINES = """
local bufnr, start_row, end_row, reg = ...
local lines = vim.api.nvim_buf_get_lines(bufnr, start_row, end_row, false)
vim.fn.setreg(reg, lines, "l")
return lines
"""

_LUA_YANK_TEXT = """
local bufnr, sr, sc, er, ec, reg = ...
local lines = vim.api.nvim_buf_get_text(bufnr, sr, sc, er, ec, {})
vim.fn.setreg(reg, lines, "v")
return lines
"""

_LUA_TREESITTER_QUERY = """
local bufnr, query_str, lang, start_row, end_row, max_captures = ...
local resolved_lang = lang
if resolved_lang == nil or resolved_lang == vim.NIL or resolved_lang == "" then
  local ft = vim.bo[bufnr].filetype
  if ft ~= nil and ft ~= "" then
    resolved_lang = vim.treesitter.language.get_lang(ft) or ft
  end
end
if resolved_lang == nil or resolved_lang == vim.NIL or resolved_lang == "" then
  error("Cannot determine Treesitter language; set buffer filetype or pass `lang`.")
end

local ok_parser, parser = pcall(vim.treesitter.get_parser, bufnr, resolved_lang)
if not ok_parser or parser == nil then
  error("Treesitter parser unavailable for language '" .. resolved_lang .. "': " .. tostring(parser))
end

local trees = parser:parse(true)
if not trees or not trees[1] then
  return {}
end

local root = trees[1]:root()
local query = vim.treesitter.query.parse(resolved_lang, query_str)
local out = {}
for id, node in query:iter_captures(root, bufnr, start_row, end_row) do
  local sr, sc, er, ec = node:range()
  out[#out + 1] = {
    capture = query.captures[id],
    node_type = node:type(),
    start_row = sr,
    start_col = sc,
    end_row = er,
    end_col = ec,
    text = vim.treesitter.get_node_text(node, bufnr),
  }
  if #out >= max_captures then
    break
  end
end
return out
"""

_LUA_UNDO_INFO = """
local bufnr = ...
return vim.api.nvim_buf_call(bufnr, function()
  local ut = vim.fn.undotree()
  return {
    seq_cur = ut.seq_cur or 0,
    seq_last = ut.seq_last or 0,
    save_cur = ut.save_cur or 0,
    save_last = ut.save_last or 0,
    entries_count = #(ut.entries or {}),
  }
end)
"""

_LUA_UNDO_STEP = """
local bufnr, cmd_name, steps = ...
return vim.api.nvim_buf_call(bufnr, function()
  for _ = 1, steps do
    vim.cmd("silent! " .. cmd_name)
  end
  local ut = vim.fn.undotree()
  return {
    seq_cur = ut.seq_cur or 0,
    seq_last = ut.seq_last or 0,
    save_cur = ut.save_cur or 0,
    save_last = ut.save_last or 0,
    entries_count = #(ut.entries or {}),
  }
end)
"""

_LUA_UNDO_BREAK = """
local bufnr = ...
vim.api.nvim_buf_call(bufnr, function()
  local ul = vim.bo[bufnr].undolevels
  vim.bo[bufnr].undolevels = ul
end)
"""

_LUA_DIFF_WITH_DISK = """
local bufnr, ctxlen = ...
local name = vim.api.nvim_buf_get_name(bufnr)
if name == nil or name == "" then
  error("Buffer " .. tostring(bufnr) .. " has no file path on disk.")
end
if vim.fn.filereadable(name) ~= 1 then
  error("File does not exist or is not readable on disk: " .. name)
end
local disk_lines = vim.fn.readfile(name)
local buf_lines = vim.api.nvim_buf_get_lines(bufnr, 0, -1, false)
local disk_text = table.concat(disk_lines, "\\n")
if #disk_lines > 0 then disk_text = disk_text .. "\\n" end
local buf_text = table.concat(buf_lines, "\\n")
if #buf_lines > 0 then buf_text = buf_text .. "\\n" end
return vim.diff(disk_text, buf_text, {
  result_type = "unified",
  ctxlen = ctxlen,
})
"""

_LUA_SET_EXTMARK = """
local bufnr, ns_name, row, col, end_row, end_col, hl_group, virt_text, mark_id = ...
local ns = vim.api.nvim_create_namespace(ns_name)
local opts = {}
if end_row ~= nil and end_row ~= vim.NIL then opts.end_row = end_row end
if end_col ~= nil and end_col ~= vim.NIL then opts.end_col = end_col end
if hl_group ~= nil and hl_group ~= vim.NIL and hl_group ~= "" then opts.hl_group = hl_group end
if virt_text ~= nil and virt_text ~= vim.NIL then opts.virt_text = virt_text end
if mark_id ~= nil and mark_id ~= vim.NIL then opts.id = mark_id end
return vim.api.nvim_buf_set_extmark(bufnr, ns, row, col, opts)
"""

_LUA_GET_EXTMARKS = """
local bufnr, ns_name, start_row, end_row = ...
local ns = vim.api.nvim_create_namespace(ns_name)
local start_pos = { start_row, 0 }
local end_pos = end_row < 0 and -1 or { end_row, -1 }
local marks = vim.api.nvim_buf_get_extmarks(bufnr, ns, start_pos, end_pos, { details = true })
local out = {}
for _, m in ipairs(marks) do
  local details = m[4] or {}
  out[#out + 1] = {
    id = m[1],
    row = m[2],
    col = m[3],
    end_row = details.end_row,
    end_col = details.end_col,
    hl_group = details.hl_group,
    virt_text = details.virt_text,
  }
end
return out
"""

_LUA_CLEAR_EXTMARKS = """
local bufnr, ns_name, start_row, end_row = ...
local ns = vim.api.nvim_create_namespace(ns_name)
vim.api.nvim_buf_clear_namespace(bufnr, ns, start_row, end_row)
"""

_LUA_LSP_CLIENTS = """
local bufnr = ...
local out = {}
for _, c in ipairs(vim.lsp.get_clients({ bufnr = bufnr })) do
  out[#out + 1] = {
    id = c.id,
    name = c.name,
    root_dir = c.config and c.config.root_dir or nil,
  }
end
return out
"""

_LUA_LSP_REQUEST = """
local bufnr, method, row, col, timeout_ms, extra_params = ...
local clients = vim.lsp.get_clients({ bufnr = bufnr })
if #clients == 0 then
  return {}
end
local params = {
  textDocument = vim.lsp.util.make_text_document_params(bufnr),
  position = { line = row, character = col },
}
if extra_params ~= nil and extra_params ~= vim.NIL then
  for k, v in pairs(extra_params) do
    params[k] = v
  end
end
local responses, err = vim.lsp.buf_request_sync(bufnr, method, params, timeout_ms)
if err ~= nil then
  error("LSP request '" .. method .. "' failed: " .. tostring(err))
end
local out = {}
for client_id, resp in pairs(responses or {}) do
  local client = vim.lsp.get_client_by_id(client_id)
  out[#out + 1] = {
    client_id = client_id,
    client_name = client and client.name or tostring(client_id),
    result = resp.result,
    error = resp.err,
  }
end
return out
"""

_LUA_URI_TO_FNAME = """
local uri = ...
return vim.uri_to_fname(uri)
"""

_LUA_LSP_CODE_ACTIONS = """
local bufnr, start_row, start_col, end_row, end_col, only_kinds, timeout_ms = ...
if only_kinds == vim.NIL then only_kinds = nil end

local clients = vim.lsp.get_clients({ bufnr = bufnr })
if #clients == 0 then
  return {}
end

local function collect_lsp_diagnostics()
  local diags = {}
  for _, d in ipairs(vim.diagnostic.get(bufnr)) do
    local d_start = d.lnum or 0
    local d_end = d.end_lnum or d_start
    if d_end >= start_row and d_start <= end_row then
      local raw_lsp = d.user_data and d.user_data.lsp or nil
      if type(raw_lsp) == "table" then
        diags[#diags + 1] = raw_lsp
      else
        diags[#diags + 1] = {
          range = {
            start = { line = d_start, character = d.col or 0 },
            ["end"] = { line = d_end, character = d.end_col or (d.col or 0) },
          },
          severity = d.severity,
          message = d.message or "",
          source = d.source,
          code = d.code,
        }
      end
    end
  end
  return diags
end

local function request_client(client, method, params)
  if type(client.request_sync) == "function" then
    return client:request_sync(method, params, timeout_ms, bufnr)
  end
  return nil, "client does not support request_sync"
end

local context = { diagnostics = collect_lsp_diagnostics() }
if type(only_kinds) == "table" and #only_kinds > 0 then
  context.only = only_kinds
end

local params = {
  textDocument = vim.lsp.util.make_text_document_params(bufnr),
  range = {
    start = { line = start_row, character = start_col },
    ["end"] = { line = end_row, character = end_col },
  },
  context = context,
}

local out = {}
local idx = 0
for _, client in ipairs(clients) do
  local supports = true
  if type(client.supports_method) == "function" then
    supports = client:supports_method("textDocument/codeAction", bufnr)
  end
  if supports then
    local resp = request_client(client, "textDocument/codeAction", params)
    local result = resp and resp.result or nil
    if type(result) == "table" then
      for _, action in ipairs(result) do
        if type(action) == "table" then
          out[#out + 1] = {
            index = idx,
            client_id = client.id,
            client_name = client.name,
            title = action.title or "",
            kind = action.kind or "",
            is_preferred = action.isPreferred == true,
            has_edit = action.edit ~= nil,
            has_command = action.command ~= nil,
          }
          idx = idx + 1
        end
      end
    end
  end
end
return out
"""

_LUA_APPLY_LSP_CODE_ACTION = """
local bufnr, start_row, start_col, end_row, end_col, target_index, target_title, only_kinds, timeout_ms = ...
if target_index == vim.NIL then target_index = nil end
if target_title == vim.NIL then target_title = nil end
if only_kinds == vim.NIL then only_kinds = nil end

local clients = vim.lsp.get_clients({ bufnr = bufnr })
if #clients == 0 then
  error("No LSP clients attached to buffer " .. tostring(bufnr))
end

local function collect_lsp_diagnostics()
  local diags = {}
  for _, d in ipairs(vim.diagnostic.get(bufnr)) do
    local d_start = d.lnum or 0
    local d_end = d.end_lnum or d_start
    if d_end >= start_row and d_start <= end_row then
      local raw_lsp = d.user_data and d.user_data.lsp or nil
      if type(raw_lsp) == "table" then
        diags[#diags + 1] = raw_lsp
      else
        diags[#diags + 1] = {
          range = {
            start = { line = d_start, character = d.col or 0 },
            ["end"] = { line = d_end, character = d.end_col or (d.col or 0) },
          },
          severity = d.severity,
          message = d.message or "",
          source = d.source,
          code = d.code,
        }
      end
    end
  end
  return diags
end

local context = { diagnostics = collect_lsp_diagnostics() }
if type(only_kinds) == "table" and #only_kinds > 0 then
  context.only = only_kinds
end

local params = {
  textDocument = vim.lsp.util.make_text_document_params(bufnr),
  range = {
    start = { line = start_row, character = start_col },
    ["end"] = { line = end_row, character = end_col },
  },
  context = context,
}

local candidates = {}
local idx = 0
for _, client in ipairs(clients) do
  local supports = true
  if type(client.supports_method) == "function" then
    supports = client:supports_method("textDocument/codeAction", bufnr)
  end
  if supports then
    local resp = client:request_sync("textDocument/codeAction", params, timeout_ms, bufnr)
    local result = resp and resp.result or nil
    if type(result) == "table" then
      for _, action in ipairs(result) do
        if type(action) == "table" then
          candidates[#candidates + 1] = {
            index = idx,
            client = client,
            action = action,
          }
          idx = idx + 1
        end
      end
    end
  end
end

if #candidates == 0 then
  error("No LSP code actions available for the requested range.")
end

local chosen = nil
if target_index ~= nil then
  for _, c in ipairs(candidates) do
    if c.index == target_index then
      chosen = c
      break
    end
  end
  if chosen == nil then
    error("Code action index " .. tostring(target_index) .. " out of range (0.." .. tostring(#candidates - 1) .. ").")
  end
elseif target_title ~= nil and target_title ~= "" then
  local needle = string.lower(target_title)
  for _, c in ipairs(candidates) do
    if string.lower(c.action.title or "") == needle then
      chosen = c
      break
    end
  end
  if chosen == nil then
    for _, c in ipairs(candidates) do
      if string.find(string.lower(c.action.title or ""), needle, 1, true) ~= nil then
        chosen = c
        break
      end
    end
  end
  if chosen == nil then
    error("No LSP code action matching title '" .. tostring(target_title) .. "'.")
  end
else
  for _, c in ipairs(candidates) do
    if c.action.isPreferred == true then
      chosen = c
      break
    end
  end
  if chosen == nil then
    chosen = candidates[1]
  end
end

local client = chosen.client
local action = chosen.action

-- Resolve lazy code action if edit is absent and server supports codeAction/resolve
if action.edit == nil and type(client.supports_method) == "function" and client:supports_method("codeAction/resolve", bufnr) then
  local resolved_resp = client:request_sync("codeAction/resolve", action, timeout_ms, bufnr)
  if resolved_resp and type(resolved_resp.result) == "table" then
    action = resolved_resp.result
  end
end

-- Create undo break on target buffer before applying in-memory edits
vim.api.nvim_buf_call(bufnr, function()
  vim.cmd("let &undolevels = &undolevels")
end)

local before_ticks = {}
for _, b in ipairs(vim.api.nvim_list_bufs()) do
  if vim.api.nvim_buf_is_valid(b) and vim.api.nvim_buf_is_loaded(b) then
    before_ticks[b] = vim.api.nvim_buf_get_changedtick(b)
  end
end

if action.edit ~= nil then
  local enc = client.offset_encoding or "utf-16"
  vim.lsp.util.apply_workspace_edit(action.edit, enc)
end

local cmd = nil
if type(action.command) == "table" then
  cmd = action.command
elseif type(action.command) == "string" then
  -- Legacy LSP Command object returned directly instead of CodeAction
  cmd = action
end

if cmd ~= nil then
  if type(client.exec_cmd) == "function" then
    client:exec_cmd(cmd, { bufnr = bufnr })
  else
    client:request_sync("workspace/executeCommand", cmd, timeout_ms, bufnr)
  end
end

local modified_bufs = {}
for _, b in ipairs(vim.api.nvim_list_bufs()) do
  if vim.api.nvim_buf_is_valid(b) and vim.api.nvim_buf_is_loaded(b) then
    local tick = vim.api.nvim_buf_get_changedtick(b)
    if before_ticks[b] == nil or tick ~= before_ticks[b] then
      modified_bufs[#modified_bufs + 1] = {
        buffer = b,
        name = vim.api.nvim_buf_get_name(b),
        modified = vim.bo[b].modified == true,
        line_count = vim.api.nvim_buf_line_count(b),
      }
    end
  end
end

return {
  applied = true,
  index = chosen.index,
  title = action.title or "",
  kind = action.kind or "",
  client_id = client.id,
  client_name = client.name,
  modified_buffers = modified_bufs,
  saved = false,
}
"""


@dataclass(frozen=True)
class BufferInfo:
    """Metadata snapshot for a Neovim buffer."""

    number: int
    name: str
    filetype: str
    line_count: int
    modified: bool
    loaded: bool
    listed: bool

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return asdict(self)


@dataclass(frozen=True)
class TreesitterCapture:
    """A single capture produced by a Neovim Treesitter query."""

    capture: str
    node_type: str
    start_row: int
    start_col: int
    end_row: int
    end_col: int
    text: str

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return asdict(self)


@dataclass(frozen=True)
class UndoInfo:
    """Summary of a buffer's Neovim undo tree state."""

    seq_cur: int
    seq_last: int
    save_cur: int
    save_last: int
    entries_count: int

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return asdict(self)


@dataclass(frozen=True)
class ExtmarkInfo:
    """Snapshot of a Neovim extmark in a buffer."""

    id: int
    row: int
    col: int
    end_row: int | None = None
    end_col: int | None = None
    hl_group: str | None = None
    virt_text: list[list[str]] | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return asdict(self)


def _format_hover_contents(contents: Any) -> str:
    """Extract readable text from an LSP Hover `contents` payload."""
    if isinstance(contents, str):
        return contents
    if isinstance(contents, dict):
        return str(contents.get("value", ""))
    if isinstance(contents, list):
        parts = [_format_hover_contents(item) for item in contents]
        return "\n\n".join(p for p in parts if p)
    return ""


class BufferHandle:
    """Ergonomic object wrapper around a live pynvim Buffer handle.

    All read/write operations execute directly against the remote Neovim buffer
    without copying the entire buffer unless explicitly requested.
    """

    def __init__(self, nvim: Nvim, buffer: Buffer) -> None:
        self._nvim = nvim
        self._buffer = buffer

    @property
    def raw(self) -> Buffer:
        """Underlying pynvim Buffer for direct low-level API access."""
        return self._buffer

    @property
    def number(self) -> int:
        return int(self._buffer.number)

    @property
    def name(self) -> str:
        return str(self._buffer.name)

    @property
    def line_count(self) -> int:
        return int(self._buffer.api.line_count())

    @property
    def modified(self) -> bool:
        return bool(self._nvim.api.get_option_value("modified", {"buf": self.number}))

    @property
    def filetype(self) -> str:
        return str(self._nvim.api.get_option_value("filetype", {"buf": self.number}))

    @filetype.setter
    def filetype(self, value: str) -> None:
        self._nvim.api.set_option_value("filetype", value, {"buf": self.number})

    @property
    def loaded(self) -> bool:
        return bool(self._nvim.api.buf_is_loaded(self._buffer))

    @property
    def listed(self) -> bool:
        return bool(self._nvim.api.get_option_value("buflisted", {"buf": self.number}))

    def info(self) -> BufferInfo:
        """Return metadata about this buffer."""
        return BufferInfo(
            number=self.number,
            name=self.name,
            filetype=self.filetype,
            line_count=self.line_count,
            modified=self.modified,
            loaded=self.loaded,
            listed=self.listed,
        )

    def read_lines(self, start: int = 0, end: int | None = None) -> list[str]:
        """Read 0-based line slice `[start, end)` from the buffer.

        Pass `end=None` to read through the last line.
        """
        stop = -1 if end is None else end
        return list(self._buffer.api.get_lines(start, stop, False))

    def replace_lines(self, start: int, end: int, lines: Sequence[str]) -> None:
        """Replace 0-based line range `[start, end)` with `lines`.

        Use `start == end` to insert lines without deleting existing ones,
        or `lines=[]` to delete `[start, end)`.
        """
        self._buffer.api.set_lines(start, end, False, list(lines))

    def set_text(
        self,
        start_row: int,
        start_col: int,
        end_row: int,
        end_col: int,
        replacement: Sequence[str],
    ) -> None:
        """Surgically replace text between 0-based `(row, byte_col)` positions.

        Backed by `nvim_buf_set_text`: preserves undo history, marks, extmarks,
        and only transfers the replacement payload over RPC.
        """
        self._buffer.api.set_text(
            start_row,
            start_col,
            end_row,
            end_col,
            list(replacement),
        )

    def append_lines(self, lines: Sequence[str]) -> None:
        """Append lines to the end of the buffer."""
        count = self.line_count
        if count == 1 and self.read_lines(0, 1) == [""]:
            self.replace_lines(0, 1, lines)
        else:
            self.replace_lines(count, count, lines)

    def yank_lines(self, start: int, end: int, register: str = '"') -> list[str]:
        """Yank 0-based line range `[start, end)` into a Neovim register (linewise)."""
        result = self._nvim.exec_lua(_LUA_YANK_LINES, self.number, start, end, register)
        return list(result)

    def yank_text(
        self,
        start_row: int,
        start_col: int,
        end_row: int,
        end_col: int,
        register: str = '"',
    ) -> list[str]:
        """Yank 0-based `(row, byte_col)` span into a Neovim register (charwise)."""
        result = self._nvim.exec_lua(
            _LUA_YANK_TEXT,
            self.number,
            start_row,
            start_col,
            end_row,
            end_col,
            register,
        )
        return list(result)

    def search(self, query: str, max_matches: int = 50) -> list[dict[str, Any]]:
        """Search for literal substring `query` inside Neovim via Lua.

        Runs in-process inside Neovim so large buffers are not transferred over RPC.
        Returns a list of `{row, col, line}` dicts (0-based row and byte col).
        """
        if max_matches <= 0:
            return []
        result = self._nvim.exec_lua(_LUA_SEARCH_BUFFER, self.number, query, max_matches)
        return list(result)

    def treesitter_query(
        self,
        query: str,
        *,
        lang: str | None = None,
        start_row: int = 0,
        end_row: int = -1,
        max_captures: int = 200,
    ) -> list[TreesitterCapture]:
        """Run a Treesitter S-expression query in-process against this buffer."""
        if max_captures <= 0:
            return []
        rows = self._nvim.exec_lua(
            _LUA_TREESITTER_QUERY,
            self.number,
            query,
            lang,
            start_row,
            end_row,
            max_captures,
        )
        return [TreesitterCapture(**item) for item in rows]

    def undo_break(self) -> None:
        """Start a new undo block so subsequent edits undo independently."""
        self._nvim.exec_lua(_LUA_UNDO_BREAK, self.number)

    def undo_info(self) -> UndoInfo:
        """Return summary metadata about this buffer's undo tree."""
        data = self._nvim.exec_lua(_LUA_UNDO_INFO, self.number)
        return UndoInfo(**data)

    def undo(self, steps: int = 1) -> UndoInfo:
        """Undo `steps` change blocks in this buffer."""
        if steps < 1:
            return self.undo_info()
        data = self._nvim.exec_lua(_LUA_UNDO_STEP, self.number, "undo", steps)
        return UndoInfo(**data)

    def redo(self, steps: int = 1) -> UndoInfo:
        """Redo `steps` change blocks in this buffer."""
        if steps < 1:
            return self.undo_info()
        data = self._nvim.exec_lua(_LUA_UNDO_STEP, self.number, "redo", steps)
        return UndoInfo(**data)

    def diff_with_disk(self, *, context: int = 3) -> str:
        """Compute unified diff between the file on disk and this live buffer."""
        return str(self._nvim.exec_lua(_LUA_DIFF_WITH_DISK, self.number, context))

    def set_extmark(
        self,
        row: int,
        col: int,
        *,
        namespace: str = "nvim_pybridge",
        end_row: int | None = None,
        end_col: int | None = None,
        hl_group: str | None = None,
        virt_text: Sequence[Sequence[str]] | None = None,
        mark_id: int | None = None,
    ) -> int:
        """Place a highlight or virtual-text extmark in this buffer and return its ID."""
        vt_payload = [list(chunk) for chunk in virt_text] if virt_text is not None else None
        result = self._nvim.exec_lua(
            _LUA_SET_EXTMARK,
            self.number,
            namespace,
            row,
            col,
            end_row,
            end_col,
            hl_group,
            vt_payload,
            mark_id,
        )
        return int(result)

    def get_extmarks(
        self,
        *,
        namespace: str = "nvim_pybridge",
        start_row: int = 0,
        end_row: int = -1,
    ) -> list[ExtmarkInfo]:
        """List extmarks in `namespace` across 0-based rows `[start_row, end_row]`."""
        rows = self._nvim.exec_lua(_LUA_GET_EXTMARKS, self.number, namespace, start_row, end_row)
        return [ExtmarkInfo(**item) for item in rows]

    def clear_extmarks(
        self,
        *,
        namespace: str = "nvim_pybridge",
        start_row: int = 0,
        end_row: int = -1,
    ) -> None:
        """Clear extmarks in `namespace` across 0-based rows `[start_row, end_row]`."""
        self._nvim.exec_lua(_LUA_CLEAR_EXTMARKS, self.number, namespace, start_row, end_row)

    def lsp_clients(self) -> list[dict[str, Any]]:
        """List LSP clients attached to this buffer."""
        return list(self._nvim.exec_lua(_LUA_LSP_CLIENTS, self.number))

    def lsp_request(
        self,
        method: str,
        row: int,
        col: int,
        *,
        timeout_ms: int = 3000,
        extra_params: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Send a synchronous LSP request for `(row, col)` to all attached clients."""
        rows = self._nvim.exec_lua(
            _LUA_LSP_REQUEST,
            self.number,
            method,
            row,
            col,
            timeout_ms,
            extra_params,
        )
        return list(rows)

    def _normalize_lsp_locations(self, responses: list[dict[str, Any]]) -> list[dict[str, Any]]:
        locations: list[dict[str, Any]] = []
        for resp in responses:
            res = resp.get("result")
            if not res:
                continue
            items = res if isinstance(res, list) else [res]
            for item in items:
                if not isinstance(item, dict):
                    continue
                uri = item.get("uri") or item.get("targetUri")
                rng = item.get("range") or item.get("targetSelectionRange") or item.get("targetRange")
                if not uri or not rng:
                    continue
                path = str(self._nvim.exec_lua(_LUA_URI_TO_FNAME, uri))
                start = rng.get("start", {})
                end = rng.get("end", {})
                locations.append(
                    {
                        "client": resp.get("client_name"),
                        "path": path,
                        "start_row": int(start.get("line", 0)),
                        "start_col": int(start.get("character", 0)),
                        "end_row": int(end.get("line", 0)),
                        "end_col": int(end.get("character", 0)),
                    }
                )
        return locations

    def lsp_hover(self, row: int, col: int, *, timeout_ms: int = 3000) -> list[dict[str, Any]]:
        """Request `textDocument/hover` at 0-based `(row, col)` from attached LSP clients."""
        responses = self.lsp_request("textDocument/hover", row, col, timeout_ms=timeout_ms)
        out: list[dict[str, Any]] = []
        for resp in responses:
            res = resp.get("result")
            if not isinstance(res, dict):
                continue
            text = _format_hover_contents(res.get("contents"))
            if text:
                out.append(
                    {
                        "client": resp.get("client_name"),
                        "text": text,
                        "range": res.get("range"),
                    }
                )
        return out

    def lsp_definition(self, row: int, col: int, *, timeout_ms: int = 3000) -> list[dict[str, Any]]:
        """Request `textDocument/definition` at 0-based `(row, col)` from attached LSP clients."""
        responses = self.lsp_request("textDocument/definition", row, col, timeout_ms=timeout_ms)
        return self._normalize_lsp_locations(responses)

    def lsp_references(
        self,
        row: int,
        col: int,
        *,
        include_declaration: bool = True,
        timeout_ms: int = 3000,
    ) -> list[dict[str, Any]]:
        """Request `textDocument/references` at 0-based `(row, col)` from attached LSP clients."""
        responses = self.lsp_request(
            "textDocument/references",
            row,
            col,
            timeout_ms=timeout_ms,
            extra_params={"context": {"includeDeclaration": include_declaration}},
        )
        return self._normalize_lsp_locations(responses)

    def lsp_code_actions(
        self,
        row: int,
        col: int = 0,
        *,
        end_row: int | None = None,
        end_col: int | None = None,
        only: Sequence[str] | None = None,
        timeout_ms: int = 3000,
    ) -> list[dict[str, Any]]:
        """List available LSP code actions (quickfixes, organize imports, refactors) for a range."""
        e_row = row if end_row is None else end_row
        e_col = col if end_col is None else end_col
        only_list = list(only) if only else None
        rows = self._nvim.exec_lua(
            _LUA_LSP_CODE_ACTIONS,
            self.number,
            row,
            col,
            e_row,
            e_col,
            only_list,
            timeout_ms,
        )
        return list(rows)

    def apply_lsp_code_action(
        self,
        row: int,
        col: int = 0,
        *,
        end_row: int | None = None,
        end_col: int | None = None,
        index: int | None = None,
        title: str | None = None,
        only: Sequence[str] | None = None,
        timeout_ms: int = 3000,
    ) -> dict[str, Any]:
        """Resolve and apply an LSP code action in memory (undoable, never auto-saves).

        Selects by 0-based `index` (from `lsp_code_actions`) or case-insensitive `title`
        substring; if neither is given, applies the server's preferred action (or first).
        """
        e_row = row if end_row is None else end_row
        e_col = col if end_col is None else end_col
        only_list = list(only) if only else None
        result = self._nvim.exec_lua(
            _LUA_APPLY_LSP_CODE_ACTION,
            self.number,
            row,
            col,
            e_row,
            e_col,
            index,
            title,
            only_list,
            timeout_ms,
        )
        return dict(result)

    def save(self, path: str | None = None) -> None:
        """Write this buffer to disk (optionally to a new `path`)."""
        def _write() -> None:
            if path is not None:
                self._nvim.api.cmd({"cmd": "write", "args": [path]}, {})
            else:
                self._nvim.api.cmd({"cmd": "write"}, {})

        current = self._nvim.current.buffer
        if current.number == self.number:
            _write()
            return

        # Temporarily execute :write in this buffer's context without disturbing layout.
        self._nvim.exec_lua(
            """
            local bufnr, target = ...
            vim.api.nvim_buf_call(bufnr, function()
              if target ~= nil and target ~= vim.NIL and target ~= "" then
                vim.api.nvim_cmd({ cmd = "write", args = { target } }, {})
              else
                vim.api.nvim_cmd({ cmd = "write" }, {})
              end
            end)
            """,
            self.number,
            path,
        )

    def __repr__(self) -> str:
        return f"BufferHandle(number={self.number}, name={self.name!r})"
