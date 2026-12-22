"""Thin MCP stdio server exposing NvimAgent buffer tools over pynvim."""

from __future__ import annotations

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import os
from typing import Any, Callable, TypeVar

from mcp.server import MCPServer

from nvim_agent.client import NvimAgent

T = TypeVar("T")


class _SessionManager:
    """Runs all pynvim operations on a dedicated single worker thread.

    Why a dedicated thread?
    1. `pynvim` drives its own internal asyncio event loop via `run_until_complete`,
       which raises `RuntimeError` if invoked directly on MCP's running event loop thread.
    2. `pynvim` sessions are not safe for concurrent multi-thread access; a single
       worker thread guarantees strict thread affinity while keeping MCP non-blocking.
    """

    def __init__(
        self,
        *,
        socket_path: str | None = None,
        embed: bool = False,
    ) -> None:
        self._socket_path = socket_path
        self._embed = embed
        self._agent: NvimAgent | None = None
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pynvim")

    def _get_sync(self) -> NvimAgent:
        if self._agent is not None:
            try:
                self._agent.raw.api.get_mode()
                return self._agent
            except Exception:
                self._close_agent_sync()

        if self._embed or os.environ.get("NVIM_AGENT_EMBED") == "1":
            self._agent = NvimAgent.embed()
        else:
            self._agent = NvimAgent.from_socket(self._socket_path)
        return self._agent

    def _close_agent_sync(self) -> None:
        if self._agent is not None:
            try:
                self._agent.close()
            except Exception:
                pass
            self._agent = None

    async def run(self, fn: Callable[[NvimAgent], T]) -> T:
        """Execute `fn(agent)` on the dedicated pynvim worker thread."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._executor, lambda: fn(self._get_sync()))

    async def aclose(self) -> None:
        """Close the pynvim session and shut down the worker thread."""
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(self._executor, self._close_agent_sync)
        self._executor.shutdown(wait=True)


def create_server(
    *,
    socket_path: str | None = None,
    embed: bool = False,
) -> tuple[MCPServer, _SessionManager]:
    """Create an MCPServer exposing Neovim buffer operations."""
    sessions = _SessionManager(socket_path=socket_path, embed=embed)

    @asynccontextmanager
    async def lifespan(_server: MCPServer):
        try:
            yield
        finally:
            await sessions.aclose()

    mcp = MCPServer(
        name="nvim-agent",
        instructions=(
            "Tools for inspecting and editing live Neovim buffers via pynvim. "
            "Prefer `set_buffer_text` for surgical word/character edits, "
            "`read_buffer_lines` with explicit slices on large buffers, "
            "`treesitter_query` for structural code inspection, and "
            "`diff_buffer_with_disk` to inspect unsaved changes."
        ),
        lifespan=lifespan,
    )

    @mcp.tool()
    async def list_buffers(listed_only: bool = True) -> list[dict[str, Any]]:
        """List open Neovim buffers with number, path, filetype, line_count, and modified flag."""
        return await sessions.run(
            lambda a: [info.to_dict() for info in a.buffers(listed_only=listed_only)]
        )

    @mcp.tool()
    async def get_cursor_context() -> dict[str, Any]:
        """Return the current buffer, 0-based cursor row/col, and text of the cursor line."""
        return await sessions.run(lambda a: a.cursor().to_dict())

    @mcp.tool()
    async def get_visual_selection() -> dict[str, Any] | None:
        """Return the active visual selection, or last visual selection (`'<`..`'>`), or null."""
        def _op(a: NvimAgent) -> dict[str, Any] | None:
            sel = a.visual_selection()
            return None if sel is None else sel.to_dict()

        return await sessions.run(_op)

    @mcp.tool()
    async def read_buffer_lines(
        buffer: int | str | None = None,
        start: int = 0,
        end: int | None = None,
    ) -> dict[str, Any]:
        """Read 0-based line range `[start, end)` from a buffer (defaults to current buffer)."""
        def _op(a: NvimAgent) -> dict[str, Any]:
            handle = a.buffer(buffer)
            lines = handle.read_lines(start, end)
            return {
                "buffer": handle.number,
                "name": handle.name,
                "start": start,
                "end": start + len(lines),
                "line_count": handle.line_count,
                "lines": lines,
            }

        return await sessions.run(_op)

    @mcp.tool()
    async def set_buffer_text(
        start_row: int,
        start_col: int,
        end_row: int,
        end_col: int,
        replacement: list[str],
        buffer: int | str | None = None,
    ) -> dict[str, Any]:
        """Surgically replace text between 0-based `(row, byte_col)` positions (`nvim_buf_set_text`)."""
        def _op(a: NvimAgent) -> dict[str, Any]:
            handle = a.buffer(buffer)
            handle.set_text(start_row, start_col, end_row, end_col, replacement)
            return {
                "buffer": handle.number,
                "modified": handle.modified,
                "line_count": handle.line_count,
            }

        return await sessions.run(_op)

    @mcp.tool()
    async def replace_buffer_lines(
        start: int,
        end: int,
        lines: list[str],
        buffer: int | str | None = None,
    ) -> dict[str, Any]:
        """Replace 0-based line range `[start, end)` with `lines` (`nvim_buf_set_lines`)."""
        def _op(a: NvimAgent) -> dict[str, Any]:
            handle = a.buffer(buffer)
            handle.replace_lines(start, end, lines)
            return {
                "buffer": handle.number,
                "modified": handle.modified,
                "line_count": handle.line_count,
            }

        return await sessions.run(_op)

    @mcp.tool()
    async def get_register(register: str = '"') -> dict[str, Any]:
        """Read a Neovim register (default unnamed `\"`, or `+`, `*`, `0`-`9`, `a`-`z`)."""
        return await sessions.run(lambda a: a.get_register(register).to_dict())

    @mcp.tool()
    async def set_register(
        register: str,
        value: str | list[str],
        regtype: str | None = None,
    ) -> dict[str, Any]:
        """Write text or lines into a Neovim register and return its updated state."""
        def _op(a: NvimAgent) -> dict[str, Any]:
            a.set_register(register, value, regtype=regtype)
            return a.get_register(register).to_dict()

        return await sessions.run(_op)

    @mcp.tool()
    async def yank_lines(
        start: int,
        end: int,
        register: str = '"',
        buffer: int | str | None = None,
    ) -> dict[str, Any]:
        """Yank 0-based line range `[start, end)` from a buffer into a Neovim register."""
        def _op(a: NvimAgent) -> dict[str, Any]:
            handle = a.buffer(buffer)
            lines = handle.yank_lines(start, end, register=register)
            return {
                "buffer": handle.number,
                "register": register,
                "lines": lines,
            }

        return await sessions.run(_op)

    @mcp.tool()
    async def yank_text(
        start_row: int,
        start_col: int,
        end_row: int,
        end_col: int,
        register: str = '"',
        buffer: int | str | None = None,
    ) -> dict[str, Any]:
        """Yank 0-based `(row, byte_col)` span from a buffer into a Neovim register."""
        def _op(a: NvimAgent) -> dict[str, Any]:
            handle = a.buffer(buffer)
            lines = handle.yank_text(start_row, start_col, end_row, end_col, register=register)
            return {
                "buffer": handle.number,
                "register": register,
                "lines": lines,
            }

        return await sessions.run(_op)

    @mcp.tool()
    async def search_buffer(
        query: str,
        buffer: int | str | None = None,
        max_matches: int = 50,
    ) -> list[dict[str, Any]]:
        """Search a buffer in-process inside Neovim for literal substring `query`."""
        return await sessions.run(
            lambda a: a.buffer(buffer).search(query, max_matches=max_matches)
        )

    @mcp.tool()
    async def treesitter_query(
        query: str,
        buffer: int | str | None = None,
        lang: str | None = None,
        start_row: int = 0,
        end_row: int = -1,
        max_captures: int = 200,
    ) -> list[dict[str, Any]]:
        """Run a Treesitter S-expression query against a buffer in-process inside Neovim."""
        return await sessions.run(
            lambda a: [
                c.to_dict()
                for c in a.buffer(buffer).treesitter_query(
                    query,
                    lang=lang,
                    start_row=start_row,
                    end_row=end_row,
                    max_captures=max_captures,
                )
            ]
        )

    @mcp.tool()
    async def undo_break(buffer: int | str | None = None) -> dict[str, Any]:
        """Start a new undo block in a buffer so subsequent edits undo independently."""
        def _op(a: NvimAgent) -> dict[str, Any]:
            handle = a.buffer(buffer)
            handle.undo_break()
            return handle.undo_info().to_dict()

        return await sessions.run(_op)

    @mcp.tool()
    async def get_undo_info(buffer: int | str | None = None) -> dict[str, Any]:
        """Return summary metadata about a buffer's undo tree."""
        return await sessions.run(lambda a: a.buffer(buffer).undo_info().to_dict())

    @mcp.tool()
    async def undo(steps: int = 1, buffer: int | str | None = None) -> dict[str, Any]:
        """Undo `steps` change blocks in a buffer."""
        return await sessions.run(lambda a: a.buffer(buffer).undo(steps).to_dict())

    @mcp.tool()
    async def redo(steps: int = 1, buffer: int | str | None = None) -> dict[str, Any]:
        """Redo `steps` change blocks in a buffer."""
        return await sessions.run(lambda a: a.buffer(buffer).redo(steps).to_dict())

    @mcp.tool()
    async def diff_buffer_with_disk(
        buffer: int | str | None = None,
        context: int = 3,
    ) -> str:
        """Compute unified diff between the saved file on disk and the live Neovim buffer."""
        return await sessions.run(lambda a: a.buffer(buffer).diff_with_disk(context=context))

    @mcp.tool()
    async def diff_buffers(
        buf_a: int | str,
        buf_b: int | str,
        context: int = 3,
    ) -> str:
        """Compute unified diff between two open Neovim buffers in-process."""
        return await sessions.run(lambda a: a.diff_buffers(buf_a, buf_b, context=context))

    @mcp.tool()
    async def open_file(path: str) -> dict[str, Any]:
        """Open a file path in Neovim and return its buffer metadata."""
        return await sessions.run(lambda a: a.open_file(path).info().to_dict())

    @mcp.tool()
    async def save_buffer(
        buffer: int | str | None = None,
        path: str | None = None,
    ) -> dict[str, Any]:
        """Write a buffer to disk (optionally saving to a new `path`)."""
        def _op(a: NvimAgent) -> dict[str, Any]:
            handle = a.buffer(buffer)
            handle.save(path=path)
            return handle.info().to_dict()

        return await sessions.run(_op)

    @mcp.tool()
    async def get_diagnostics(buffer: int | str | None = None) -> list[dict[str, Any]]:
        """Get Neovim diagnostics (LSP/linters) for one buffer or all buffers."""
        return await sessions.run(lambda a: a.diagnostics(buffer))

    @mcp.tool()
    async def exec_lua(code: str, args: list[Any] | None = None) -> Any:
        """Execute a Lua chunk inside Neovim (pass optional args as `...`)."""
        return await sessions.run(lambda a: a.exec_lua(code, *(args or [])))

    return mcp, sessions


def main(argv: list[str] | None = None) -> None:
    """CLI entrypoint for running the nvim-agent MCP stdio server."""
    parser = argparse.ArgumentParser(description="Run the nvim-agent MCP stdio server.")
    parser.add_argument(
        "--socket",
        default=None,
        help="Path to Neovim RPC socket (defaults to NVIM_AGENT_SOCKET or NVIM env var).",
    )
    parser.add_argument(
        "--embed",
        action="store_true",
        help="Spawn an embedded headless Neovim instance instead of attaching to a socket.",
    )
    args = parser.parse_args(argv)
    server, _sessions = create_server(socket_path=args.socket, embed=args.embed)
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
