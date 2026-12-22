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
