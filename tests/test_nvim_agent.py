"""End-to-end tests for nvim_agent (embedded Neovim, socket attach, and MCP server)."""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from nvim_agent import NvimAgent
from nvim_agent.mcp_server import create_server


def _extract_mcp_result(result: Any) -> Any:
    """Normalize mcp.server.MCPServer.call_tool return value (`CallToolResult`)."""
    assert not getattr(result, "is_error", False), f"MCP tool returned error: {result}"
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        if isinstance(structured, dict) and list(structured.keys()) == ["result"]:
            return structured["result"]
        return structured
    content = getattr(result, "content", result)
    if isinstance(content, list) and content and hasattr(content[0], "text"):
        text = content[0].text
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text
    return result


def test_embedded_buffer_read_edit_and_search() -> None:
    with NvimAgent.embed() as agent:
        buf = agent.current_buffer
        buf.replace_lines(0, 1, ["alpha beta gamma", "second line", "third beta line"])

        assert buf.line_count == 3
        assert buf.read_lines(0, 2) == ["alpha beta gamma", "second line"]

        # Surgical word edit via nvim_buf_set_text (row 0, bytes 6..10 -> "beta" => "DELTA")
        buf.set_text(0, 6, 0, 10, ["DELTA"])
        assert buf.read_lines(0, 1) == ["alpha DELTA gamma"]

        # In-process Lua search
        matches = buf.search("beta")
        assert matches == [{"row": 2, "col": 6, "line": "third beta line"}]

        buf.append_lines(["fourth line"])
        assert buf.line_count == 4
        assert buf.read_lines(3, 4) == ["fourth line"]


def test_open_save_and_buffer_lookup(tmp_path: Path) -> None:
    sample = tmp_path / "example.txt"
    sample.write_text("line one\nline two\n", encoding="utf-8")

    with NvimAgent.embed() as agent:
        buf = agent.open_file(str(sample))
        assert buf.read_lines() == ["line one", "line two"]
        assert not buf.modified

        buf.set_text(1, 5, 1, 8, ["TWO"])
        assert buf.modified

        # Lookup by number and suffix
        assert agent.buffer(buf.number).number == buf.number
        assert agent.buffer("example.txt").number == buf.number

        buf.save()
        assert not buf.modified
        assert sample.read_text(encoding="utf-8") == "line one\nline TWO\n"


def test_cursor_lua_and_diagnostics() -> None:
    with NvimAgent.embed() as agent:
        buf = agent.current_buffer
        buf.replace_lines(0, 1, ["first line", "hello neovim"])
        agent.raw.current.window.cursor = (2, 6)

        ctx = agent.cursor()
        assert ctx.buffer_number == buf.number
        assert ctx.row == 1
        assert ctx.col == 6
        assert ctx.line == "hello neovim"

        # Lua execution
        assert agent.exec_lua("local a, b = ...; return a * b", 6, 7) == 42

        # Push a diagnostic via Lua and verify retrieval
        agent.exec_lua(
            """
            local bufnr = ...
            local ns = vim.api.nvim_create_namespace("nvim_agent_test")
            vim.diagnostic.set(ns, bufnr, {
              { lnum = 1, col = 0, message = "sample warning", severity = vim.diagnostic.severity.WARN }
            })
            """,
            buf.number,
        )
        diags = agent.diagnostics(buf.number)
        assert len(diags) == 1
        assert diags[0]["message"] == "sample warning"
        assert diags[0]["lnum"] == 1
        assert len(agent.diagnostics()) == 1


def test_yank_and_registers() -> None:
    with NvimAgent.embed() as agent:
        buf = agent.current_buffer
        buf.replace_lines(0, 1, ["alpha beta", "gamma delta", "omega"])

        yanked_lines = buf.yank_lines(0, 2, register="a")
        assert yanked_lines == ["alpha beta", "gamma delta"]
        reg_a = agent.get_register("a")
        assert reg_a.name == "a"
        assert reg_a.regtype == "V"
        assert reg_a.lines == ["alpha beta", "gamma delta"]

        yanked_word = buf.yank_text(0, 6, 0, 10, register="b")
        assert yanked_word == ["beta"]
        reg_b = agent.get_register("b")
        assert reg_b.regtype == "v"
        assert reg_b.text == "beta"

        agent.set_register("c", ["one", "two"], regtype="l")
        reg_c = agent.get_register("c")
        assert reg_c.lines == ["one", "two"]
        assert reg_c.regtype == "V"

        agent.set_register("d", "plain text")
        assert agent.get_register("d").text == "plain text"


def test_visual_selection_active_and_last() -> None:
    with NvimAgent.embed() as agent:
        buf = agent.current_buffer
        buf.replace_lines(0, 1, ["hello neovim world", "second line"])

        assert agent.visual_selection() is None

        # Active charwise visual selection over "neovim" (row 0, cols 6..11 inclusive)
        agent.raw.current.window.cursor = (1, 6)
        agent.exec_lua('vim.api.nvim_feedkeys("v5l", "nx", false)')
        active_sel = agent.visual_selection()
        assert active_sel is not None
        assert active_sel.active is True
        assert active_sel.mode == "v"
        assert active_sel.text == "neovim"
        assert active_sel.start_row == 0
        assert active_sel.start_col == 6

        # Exit visual mode -> falls back to last visual selection ('< .. '>)
        agent.exec_lua(
            'vim.api.nvim_feedkeys(vim.api.nvim_replace_termcodes("<Esc>", true, false, true), "nx", false)'
        )
        last_sel = agent.visual_selection()
        assert last_sel is not None
        assert last_sel.active is False
        assert last_sel.text == "neovim"

        # Linewise visual selection across both lines
        agent.raw.current.window.cursor = (1, 0)
        agent.exec_lua('vim.api.nvim_feedkeys("Vj", "nx", false)')
        line_sel = agent.visual_selection()
        assert line_sel is not None
        assert line_sel.active is True
        assert line_sel.mode == "V"
        assert line_sel.lines == ["hello neovim world", "second line"]


def test_treesitter_query_lua() -> None:
    with NvimAgent.embed() as agent:
        buf = agent.current_buffer
        buf.replace_lines(
            0,
            1,
            [
                "local function add(a, b)",
                "  return a + b",
                "end",
                "local function mul(x, y)",
                "  return x * y",
                "end",
            ],
        )
        buf.filetype = "lua"

        captures = buf.treesitter_query("(function_declaration name: (identifier) @fn_name)")
        assert [(c.capture, c.text, c.start_row) for c in captures] == [
            ("fn_name", "add", 0),
            ("fn_name", "mul", 3),
        ]

        # Explicit lang works even when filetype is empty
        buf.filetype = ""
        explicit = buf.treesitter_query(
            "(function_declaration name: (identifier) @fn)",
            lang="lua",
            max_captures=1,
        )
        assert len(explicit) == 1
        assert explicit[0].text == "add"


def test_undo_redo_and_undo_break() -> None:
    with NvimAgent.embed() as agent:
        buf = agent.current_buffer
        buf.replace_lines(0, 1, ["v1"])
        buf.undo_break()
        buf.replace_lines(0, 1, ["v2"])
        buf.undo_break()
        buf.set_text(0, 1, 0, 2, ["3"])
        assert buf.read_lines() == ["v3"]

        info = buf.undo_info()
        assert info.seq_cur >= 3

        buf.undo(1)
        assert buf.read_lines() == ["v2"]

        buf.undo(1)
        assert buf.read_lines() == ["v1"]

        buf.redo(2)
        assert buf.read_lines() == ["v3"]


def test_diff_with_disk_and_diff_buffers(tmp_path: Path) -> None:
    file_a = tmp_path / "a.txt"
    file_b = tmp_path / "b.txt"
    file_a.write_text("one\ntwo\nthree\n", encoding="utf-8")
    file_b.write_text("one\nTWO\nthree\nfour\n", encoding="utf-8")

    with NvimAgent.embed() as agent:
        buf_a = agent.open_file(str(file_a))
        assert buf_a.diff_with_disk() == ""

        buf_a.set_text(1, 0, 1, 3, ["two-edited"])
        disk_diff = buf_a.diff_with_disk()
        assert "-two" in disk_diff
        assert "+two-edited" in disk_diff

        buf_b = agent.open_file(str(file_b))
        between_diff = agent.diff_buffers(buf_a.number, buf_b.number)
        assert "-two-edited" in between_diff
        assert "+TWO" in between_diff
        assert "+four" in between_diff


def test_socket_attach(tmp_path: Path) -> None:
    sock = tmp_path / "nvim.sock"
    proc = subprocess.Popen(
        ["nvim", "--headless", "-u", "NONE", "--noplugin", "--listen", str(sock)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 5.0
        while not sock.exists():
            if time.monotonic() > deadline:
                pytest.fail("Timed out waiting for Neovim socket")
            time.sleep(0.05)

        with NvimAgent.from_socket(str(sock)) as agent:
            buf = agent.current_buffer
            buf.replace_lines(0, 1, ["via socket"])
            assert buf.read_lines() == ["via socket"]
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()


def test_mcp_server_tools(tmp_path: Path) -> None:
    sample = tmp_path / "demo.lua"
    sample.write_text("local function hello()\n  return 1\nend\n", encoding="utf-8")

    async def _run() -> None:
        server, sessions = create_server(embed=True)
        try:
            tools = await server.list_tools()
            tool_names = {t.name for t in tools}
            expected = {
                "list_buffers",
                "get_cursor_context",
                "get_visual_selection",
                "read_buffer_lines",
                "set_buffer_text",
                "replace_buffer_lines",
                "get_register",
                "set_register",
                "yank_lines",
                "yank_text",
                "search_buffer",
                "treesitter_query",
                "undo_break",
                "get_undo_info",
                "undo",
                "redo",
                "diff_buffer_with_disk",
                "diff_buffers",
                "open_file",
                "save_buffer",
                "get_diagnostics",
                "exec_lua",
            }
            assert expected.issubset(tool_names)

            await server.call_tool("open_file", {"path": str(sample)})

            # Treesitter query over MCP
            ts_res = _extract_mcp_result(
                await server.call_tool(
                    "treesitter_query",
                    {
                        "query": "(function_declaration name: (identifier) @fn)",
                        "lang": "lua",
                    },
                )
            )
            assert len(ts_res) == 1
            assert ts_res[0]["text"] == "hello"

            # Undo break + surgical edit + diff vs disk + yank + undo/redo
            await server.call_tool("undo_break", {})
            await server.call_tool(
                "set_buffer_text",
                {
                    "start_row": 1,
                    "start_col": 9,
                    "end_row": 1,
                    "end_col": 10,
                    "replacement": ["42"],
                },
            )

            diff_res = _extract_mcp_result(await server.call_tool("diff_buffer_with_disk", {}))
            assert "-  return 1" in diff_res
            assert "+  return 42" in diff_res

            await server.call_tool("yank_lines", {"start": 0, "end": 3, "register": "z"})
            reg_res = _extract_mcp_result(await server.call_tool("get_register", {"register": "z"}))
            assert reg_res["lines"][1] == "  return 42"

            await server.call_tool("undo", {"steps": 1})
            read_after_undo = _extract_mcp_result(
                await server.call_tool("read_buffer_lines", {"start": 1, "end": 2})
            )
            assert read_after_undo["lines"] == ["  return 1"]

            await server.call_tool("redo", {"steps": 1})
            read_after_redo = _extract_mcp_result(
                await server.call_tool("read_buffer_lines", {"start": 1, "end": 2})
            )
            assert read_after_redo["lines"] == ["  return 42"]

            # Search & Lua
            search_res = _extract_mcp_result(
                await server.call_tool("search_buffer", {"query": "42"})
            )
            assert search_res == [{"row": 1, "col": 9, "line": "  return 42"}]

            lua_res = _extract_mcp_result(
                await server.call_tool(
                    "exec_lua",
                    {"code": "local x = ...; return x + 1", "args": [41]},
                )
            )
            assert lua_res == 42
        finally:
            await sessions.aclose()

    asyncio.run(_run())
