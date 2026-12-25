"""Thin MCP stdio server exposing NvimPyBridge buffer tools over pynvim."""

from __future__ import annotations

import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import os
from typing import Any, Callable, TypeVar

from mcp.server import MCPServer

from nvim_pybridge.client import NvimPyBridge
from nvim_pybridge.discovery import discover_instances, inspect_socket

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
        search_dirs: list[str] | None = None,
        allow_headless: bool = False,
    ) -> None:
        self._pinned_socket = socket_path
        self._embed = embed
        self._search_dirs = search_dirs
        self._allow_headless = allow_headless
        self._agent: NvimPyBridge | None = None
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pynvim")

    def _get_sync(self) -> NvimPyBridge:
        if self._agent is not None:
            try:
                self._agent.raw.api.get_mode()
                return self._agent
            except Exception:
                self._close_agent_sync()

        if self._embed or os.environ.get("NVIM_PYBRIDGE_EMBED") == "1":
            self._agent = NvimPyBridge.embed()
        else:
            self._agent = NvimPyBridge.auto(
                socket_path=self._pinned_socket,
                search_dirs=self._search_dirs,
                allow_headless=self._allow_headless,
            )
        return self._agent

    def _close_agent_sync(self) -> None:
        if self._agent is not None:
            try:
                self._agent.close()
            except Exception:
                pass
            self._agent = None

    async def run(self, fn: Callable[[NvimPyBridge], T]) -> T:
        """Execute `fn(agent)` on the dedicated pynvim worker thread."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._executor, lambda: fn(self._get_sync()))

    async def run_raw(self, fn: Callable[[], T]) -> T:
        """Execute a callable on the pynvim worker thread without auto-connecting."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._executor, fn)

    def _list_instances_sync(self, *, include_headless: bool = False) -> list[dict[str, Any]]:
        current_sock = self._agent.socket_path if self._agent is not None else None
        instances = discover_instances(
            search_dirs=self._search_dirs,
            include_headless=include_headless,
        )
        out: list[dict[str, Any]] = []
        for inst in instances:
            item = inst.to_dict()
            item["connected"] = bool(current_sock and os.path.realpath(inst.socket) == os.path.realpath(current_sock))
            out.append(item)
        return out

    def _connect_instance_sync(self, socket: str | None = None) -> dict[str, Any]:
        self._close_agent_sync()
        self._embed = False
        self._pinned_socket = socket
        agent = self._get_sync()
        sock = agent.socket_path
        info = inspect_socket(sock) if sock else None
        if info is not None:
            result = info.to_dict()
            result["connected"] = True
            return result
        return {
            "socket": sock,
            "connected": True,
            "current_buffer": agent.current_buffer.name,
        }

    async def list_instances(self, *, include_headless: bool = False) -> list[dict[str, Any]]:
        return await self.run_raw(lambda: self._list_instances_sync(include_headless=include_headless))

    async def connect_instance(self, socket: str | None = None) -> dict[str, Any]:
        return await self.run_raw(lambda: self._connect_instance_sync(socket))

    async def aclose(self) -> None:
        """Close the pynvim session and shut down the worker thread."""
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(self._executor, self._close_agent_sync)
        self._executor.shutdown(wait=True)


def create_server(
    *,
    socket_path: str | None = None,
    embed: bool = False,
    search_dirs: list[str] | None = None,
    allow_headless: bool = False,
) -> tuple[MCPServer, _SessionManager]:
    """Create an MCPServer exposing Neovim buffer operations."""
    sessions = _SessionManager(
        socket_path=socket_path,
        embed=embed,
        search_dirs=search_dirs,
        allow_headless=allow_headless,
    )

    @asynccontextmanager
    async def lifespan(_server: MCPServer):
        try:
            yield
        finally:
            await sessions.aclose()

    mcp = MCPServer(
        name="nvim-pybridge",
        instructions=(
            "Tools for inspecting and editing live Neovim buffers via pynvim. "
            "Auto-discovers your running Neovim when no socket is pinned; if multiple "
            "instances are open, use `list_instances` and `connect_instance`. "
            "Prefer `set_buffer_text` for surgical word/character edits, "
            "`read_buffer_lines` with explicit slices on large buffers, "
            "`treesitter_query` for structural code inspection, and "
            "`diff_buffer_with_disk` to inspect unsaved changes."
        ),
        lifespan=lifespan,
    )

    @mcp.tool()
    async def list_instances(include_headless: bool = False) -> list[dict[str, Any]]:
        """List live Neovim instances on this machine (socket, pid, cwd, has_ui, buffers)."""
        return await sessions.list_instances(include_headless=include_headless)

    @mcp.tool()
    async def connect_instance(socket: str | None = None) -> dict[str, Any]:
        """Connect and pin to a specific Neovim socket (or pass null to re-run auto-discovery)."""
        return await sessions.connect_instance(socket)

    @mcp.tool()
    async def list_buffers(listed_only: bool = True) -> list[dict[str, Any]]:
        """List open Neovim buffers with number, path, filetype, line_count, and modified flag."""
        return await sessions.run(
            lambda a: [info.to_dict() for info in a.buffers(listed_only=listed_only)]
        )

    @mcp.tool()
    async def list_windows(all_tabpages: bool = False) -> list[dict[str, Any]]:
        """List visible Neovim windows (buffer, buftype, filetype, cursor row/col, floating flag)."""
        return await sessions.run(
            lambda a: [w.to_dict() for w in a.windows(all_tabpages=all_tabpages)]
        )

    @mcp.tool()
    async def get_active_editor() -> dict[str, Any]:
        """Return the active normal editor window/buffer, skipping `:terminal` and floating windows."""
        return await sessions.run(lambda a: a.active_editor_window().to_dict())

    @mcp.tool()
    async def get_cursor_context() -> dict[str, Any]:
        """Return the current buffer, 0-based cursor row/col, and text of the cursor line."""
        return await sessions.run(lambda a: a.cursor().to_dict())

    @mcp.tool()
    async def get_visual_selection() -> dict[str, Any] | None:
        """Return the active visual selection, or last visual selection (`'<`..`'>`), or null."""
        def _op(a: NvimPyBridge) -> dict[str, Any] | None:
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
        def _op(a: NvimPyBridge) -> dict[str, Any]:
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
        def _op(a: NvimPyBridge) -> dict[str, Any]:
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
        def _op(a: NvimPyBridge) -> dict[str, Any]:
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
        def _op(a: NvimPyBridge) -> dict[str, Any]:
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
        def _op(a: NvimPyBridge) -> dict[str, Any]:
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
        def _op(a: NvimPyBridge) -> dict[str, Any]:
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
        def _op(a: NvimPyBridge) -> dict[str, Any]:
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
    async def open_buffer(
        path: str,
        content: str | list[str] | None = None,
        base_dir: str | None = None,
        reuse_editor_window: bool = True,
        focus: bool = True,
    ) -> dict[str, Any]:
        """Open an existing file or create a new named buffer in memory without auto-saving.

        Resolves relative paths against `base_dir` or Neovim's `getcwd()`, avoids E37
        when the current buffer has unsaved changes, detects filetype, and optionally
        populates `content` with an undo break.
        """
        def _op(a: NvimPyBridge) -> dict[str, Any]:
            handle = a.open_buffer(
                path,
                content=content,
                base_dir=base_dir,
                reuse_editor_window=reuse_editor_window,
                focus=focus,
            )
            info = handle.info().to_dict()
            info["exists_on_disk"] = os.path.isfile(handle.name) if handle.name else False
            info["saved"] = False
            return info

        return await sessions.run(_op)

    @mcp.tool()
    async def save_buffer(
        buffer: int | str | None = None,
        path: str | None = None,
    ) -> dict[str, Any]:
        """Write a buffer to disk (optionally saving to a new `path`)."""
        def _op(a: NvimPyBridge) -> dict[str, Any]:
            handle = a.buffer(buffer)
            handle.save(path=path)
            return handle.info().to_dict()

        return await sessions.run(_op)

    @mcp.tool()
    async def get_diagnostics(buffer: int | str | None = None) -> list[dict[str, Any]]:
        """Get Neovim diagnostics (LSP/linters) for one buffer or all buffers."""
        return await sessions.run(lambda a: a.diagnostics(buffer))

    @mcp.tool()
    async def get_quickfix() -> dict[str, Any]:
        """Read Neovim's quickfix list title and items."""
        def _op(a: NvimPyBridge) -> dict[str, Any]:
            qf = a.get_quickfix()
            return {
                "title": qf["title"],
                "items": [item.to_dict() for item in qf["items"]],
            }

        return await sessions.run(_op)

    @mcp.tool()
    async def set_quickfix(
        items: list[dict[str, Any]],
        title: str = "nvim-pybridge",
        action: str = "r",
    ) -> dict[str, Any]:
        """Populate Neovim's quickfix list (`action`: `'r'` replace, `'a'` append, `' '` new)."""
        count = await sessions.run(lambda a: a.set_quickfix(items, title=title, action=action))
        return {"title": title, "count": count}

    @mcp.tool()
    async def set_extmark(
        row: int,
        col: int,
        buffer: int | str | None = None,
        namespace: str = "nvim_pybridge",
        end_row: int | None = None,
        end_col: int | None = None,
        hl_group: str | None = None,
        virt_text: list[list[str]] | None = None,
        mark_id: int | None = None,
    ) -> dict[str, Any]:
        """Place a highlight or virtual-text extmark in a buffer and return its ID."""
        def _op(a: NvimPyBridge) -> dict[str, Any]:
            handle = a.buffer(buffer)
            ext_id = handle.set_extmark(
                row,
                col,
                namespace=namespace,
                end_row=end_row,
                end_col=end_col,
                hl_group=hl_group,
                virt_text=virt_text,
                mark_id=mark_id,
            )
            return {"buffer": handle.number, "namespace": namespace, "id": ext_id}

        return await sessions.run(_op)

    @mcp.tool()
    async def get_extmarks(
        buffer: int | str | None = None,
        namespace: str = "nvim_pybridge",
        start_row: int = 0,
        end_row: int = -1,
    ) -> list[dict[str, Any]]:
        """List extmarks in `namespace` across 0-based rows `[start_row, end_row]`."""
        return await sessions.run(
            lambda a: [
                m.to_dict()
                for m in a.buffer(buffer).get_extmarks(
                    namespace=namespace,
                    start_row=start_row,
                    end_row=end_row,
                )
            ]
        )

    @mcp.tool()
    async def clear_extmarks(
        buffer: int | str | None = None,
        namespace: str = "nvim_pybridge",
        start_row: int = 0,
        end_row: int = -1,
    ) -> dict[str, Any]:
        """Clear extmarks in `namespace` across 0-based rows `[start_row, end_row]`."""
        def _op(a: NvimPyBridge) -> dict[str, Any]:
            handle = a.buffer(buffer)
            handle.clear_extmarks(namespace=namespace, start_row=start_row, end_row=end_row)
            return {"buffer": handle.number, "namespace": namespace, "cleared": True}

        return await sessions.run(_op)

    @mcp.tool()
    async def lsp_hover(
        row: int,
        col: int,
        buffer: int | str | None = None,
        timeout_ms: int = 3000,
    ) -> list[dict[str, Any]]:
        """Query attached LSP clients for `textDocument/hover` at 0-based `(row, col)`."""
        return await sessions.run(
            lambda a: a.buffer(buffer).lsp_hover(row, col, timeout_ms=timeout_ms)
        )

    @mcp.tool()
    async def lsp_definition(
        row: int,
        col: int,
        buffer: int | str | None = None,
        timeout_ms: int = 3000,
    ) -> list[dict[str, Any]]:
        """Query attached LSP clients for `textDocument/definition` at 0-based `(row, col)`."""
        return await sessions.run(
            lambda a: a.buffer(buffer).lsp_definition(row, col, timeout_ms=timeout_ms)
        )

    @mcp.tool()
    async def lsp_references(
        row: int,
        col: int,
        buffer: int | str | None = None,
        include_declaration: bool = True,
        timeout_ms: int = 3000,
    ) -> list[dict[str, Any]]:
        """Query attached LSP clients for `textDocument/references` at 0-based `(row, col)`."""
        return await sessions.run(
            lambda a: a.buffer(buffer).lsp_references(
                row,
                col,
                include_declaration=include_declaration,
                timeout_ms=timeout_ms,
            )
        )

    @mcp.tool()
    async def lsp_code_actions(
        row: int,
        col: int = 0,
        end_row: int | None = None,
        end_col: int | None = None,
        only: list[str] | None = None,
        buffer: int | str | None = None,
        timeout_ms: int = 3000,
    ) -> list[dict[str, Any]]:
        """List available LSP code actions (quickfixes, organize imports, refactors) for a range."""
        return await sessions.run(
            lambda a: a.buffer(buffer).lsp_code_actions(
                row,
                col,
                end_row=end_row,
                end_col=end_col,
                only=only,
                timeout_ms=timeout_ms,
            )
        )

    @mcp.tool()
    async def apply_lsp_code_action(
        row: int,
        col: int = 0,
        end_row: int | None = None,
        end_col: int | None = None,
        index: int | None = None,
        title: str | None = None,
        only: list[str] | None = None,
        buffer: int | str | None = None,
        timeout_ms: int = 3000,
    ) -> dict[str, Any]:
        """Resolve and apply an LSP code action in memory (undoable, never auto-saves)."""
        return await sessions.run(
            lambda a: a.buffer(buffer).apply_lsp_code_action(
                row,
                col,
                end_row=end_row,
                end_col=end_col,
                index=index,
                title=title,
                only=only,
                timeout_ms=timeout_ms,
            )
        )

    @mcp.tool()
    async def apply_edits(edits: list[dict[str, Any]]) -> dict[str, Any]:
        """Validate and apply a multi-buffer batch of edits atomically in memory (never auto-saves).

        Each edit accepts `buffer` (number/path/suffix), `start_row`, `end_row`, and either
        `lines` (linewise replace) or `start_col`+`end_col`+`replacement` (byte-exact replace).
        """
        return await sessions.run(lambda a: a.apply_edits(edits))

    @mcp.tool()
    async def exec_lua(code: str, args: list[Any] | None = None) -> Any:
        """Execute a Lua chunk inside Neovim (pass optional args as `...`)."""
        return await sessions.run(lambda a: a.exec_lua(code, *(args or [])))

    return mcp, sessions


def main(argv: list[str] | None = None) -> None:
    """CLI entrypoint for running the nvim-pybridge MCP stdio server."""
    parser = argparse.ArgumentParser(description="Run the nvim-pybridge MCP stdio server.")
    parser.add_argument(
        "--socket",
        default=None,
        help="Path to Neovim RPC socket (defaults to NVIM_PYBRIDGE_SOCKET or NVIM env var).",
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
