"""Core NvimAgent client wrapping pynvim for socket, embedded, or plugin use."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Sequence

import pynvim
from pynvim.api import Nvim

from nvim_agent.buffers import BufferHandle, BufferInfo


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


class NvimAgent:
    """High-level Python client for interacting with Neovim via pynvim.

    Can attach to an existing Neovim RPC socket, spawn an embedded headless
    Neovim child process, or wrap an existing `pynvim.Nvim` instance.
    """

    def __init__(self, nvim: Nvim, *, owns_session: bool = True) -> None:
        self._nvim = nvim
        self._owns_session = owns_session
        self._closed = False

    @classmethod
    def from_socket(cls, path: str | None = None) -> NvimAgent:
        """Attach to a running Neovim server socket.

        Resolves socket path in order: explicit `path`, `NVIM_AGENT_SOCKET`, `NVIM`.
        """
        socket_path = path or os.environ.get("NVIM_AGENT_SOCKET") or os.environ.get("NVIM")
        if not socket_path:
            raise ValueError(
                "No Neovim socket path provided. Pass `path` or set NVIM_AGENT_SOCKET / NVIM "
                "(e.g. start Neovim with `nvim --listen /tmp/nvim.sock`)."
            )
        nvim = pynvim.attach("socket", path=socket_path)
        return cls(nvim, owns_session=True)

    @classmethod
    def embed(
        cls,
        *,
        nvim_bin: str = "nvim",
        clean: bool = True,
        extra_args: Sequence[str] = (),
    ) -> NvimAgent:
        """Spawn and attach to an embedded headless Neovim instance."""
        argv = [nvim_bin, "--embed", "--headless"]
        if clean:
            argv.extend(["-u", "NONE", "--noplugin"])
        argv.extend(extra_args)
        nvim = pynvim.attach("child", argv=argv)
        return cls(nvim, owns_session=True)

    @classmethod
    def from_nvim(cls, nvim: Nvim) -> NvimAgent:
        """Wrap an existing `pynvim.Nvim` session (e.g. inside a remote plugin)."""
        return cls(nvim, owns_session=False)

    @property
    def raw(self) -> Nvim:
        """Underlying `pynvim.Nvim` object for direct low-level API access."""
        return self._nvim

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

    def open_file(self, path: str) -> BufferHandle:
        """Open a file in Neovim and return its BufferHandle."""
        resolved = str(Path(path).expanduser().resolve())
        self._nvim.api.cmd({"cmd": "edit", "args": [resolved]}, {})
        return self.current_buffer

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
            self._nvim.close()

    def __enter__(self) -> NvimAgent:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()
