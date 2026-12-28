"""End-to-end tests for nvim_pybridge (embedded Neovim, socket attach, and MCP server)."""

from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from nvim_pybridge import (
    AmbiguousNvimInstanceError,
    NvimPyBridge,
    NvimDiscoveryError,
    discover_instances,
    resolve_socket,
)
from nvim_pybridge.mcp_server import create_server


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
    with NvimPyBridge.embed() as agent:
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

    with NvimPyBridge.embed() as agent:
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
    with NvimPyBridge.embed() as agent:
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
            local ns = vim.api.nvim_create_namespace("nvim_pybridge_test")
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
    with NvimPyBridge.embed() as agent:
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
    with NvimPyBridge.embed() as agent:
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
    with NvimPyBridge.embed() as agent:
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
    with NvimPyBridge.embed() as agent:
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

    with NvimPyBridge.embed() as agent:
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

        with NvimPyBridge.from_socket(str(sock)) as agent:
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
                "list_instances",
                "connect_instance",
                "list_buffers",
                "list_windows",
                "get_active_editor",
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
                "get_quickfix",
                "set_quickfix",
                "set_extmark",
                "get_extmarks",
                "clear_extmarks",
                "lsp_hover",
                "lsp_definition",
                "lsp_references",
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


def _spawn_listening_nvim(sock: Path, cwd: Path) -> subprocess.Popen[bytes]:
    proc = subprocess.Popen(
        ["nvim", "--headless", "-u", "NONE", "--noplugin", "--listen", str(sock)],
        cwd=str(cwd),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.monotonic() + 5.0
    while not sock.exists():
        if time.monotonic() > deadline:
            proc.kill()
            pytest.fail(f"Timed out waiting for Neovim socket {sock}")
        time.sleep(0.05)
    return proc


def _stop_proc(proc: subprocess.Popen[bytes]) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()


def test_discovery_ignores_stale_sockets_and_disambiguates_by_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NVIM", raising=False)
    monkeypatch.delenv("NVIM_PYBRIDGE_SOCKET", raising=False)

    sock_dir = tmp_path / "sockets"
    dir_a = tmp_path / "proj_a"
    dir_b = tmp_path / "proj_b"
    dir_other = tmp_path / "other"
    for d in (sock_dir, dir_a, dir_b, dir_other):
        d.mkdir()

    # Create a stale (unbound/closed) Unix socket file
    stale_sock = sock_dir / "nvim.999999.0"
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(str(stale_sock))
    s.close()

    sock_a = sock_dir / "nvim.1001.0"
    sock_b = sock_dir / "nvim.1002.0"
    proc_a = _spawn_listening_nvim(sock_a, dir_a)
    proc_b = _spawn_listening_nvim(sock_b, dir_b)
    try:
        found = discover_instances(search_dirs=[sock_dir], include_headless=True)
        assert {i.socket for i in found} == {str(sock_a), str(sock_b)}

        # Without allow_headless, headless test instances are ignored safely
        with pytest.raises(NvimDiscoveryError):
            resolve_socket(search_dirs=[sock_dir], allow_headless=False)

        # CWD disambiguation picks the exact matching project instance
        assert (
            resolve_socket(cwd=str(dir_a), search_dirs=[sock_dir], allow_headless=True)
            == str(sock_a)
        )
        assert (
            resolve_socket(cwd=str(dir_b), search_dirs=[sock_dir], allow_headless=True)
            == str(sock_b)
        )

        # Unrelated CWD refuses to guess silently
        with pytest.raises(AmbiguousNvimInstanceError) as exc_info:
            resolve_socket(cwd=str(dir_other), search_dirs=[sock_dir], allow_headless=True)
        assert len(exc_info.value.instances) == 2

        # NvimPyBridge.auto connects cleanly using CWD match
        with NvimPyBridge.auto(cwd=str(dir_a), search_dirs=[sock_dir], allow_headless=True) as agent:
            assert agent.socket_path == str(sock_a)
            assert Path(agent.eval("getcwd()")).resolve() == dir_a.resolve()
    finally:
        _stop_proc(proc_a)
        _stop_proc(proc_b)


def test_mcp_list_and_connect_instances(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NVIM", raising=False)
    monkeypatch.delenv("NVIM_PYBRIDGE_SOCKET", raising=False)

    sock_dir = tmp_path / "sockets"
    dir_a = tmp_path / "a"
    dir_b = tmp_path / "b"
    for d in (sock_dir, dir_a, dir_b):
        d.mkdir()

    sock_a = sock_dir / "nvim.2001.0"
    sock_b = sock_dir / "nvim.2002.0"
    proc_a = _spawn_listening_nvim(sock_a, dir_a)
    proc_b = _spawn_listening_nvim(sock_b, dir_b)

    async def _run() -> None:
        server, sessions = create_server(
            search_dirs=[str(sock_dir)],
            allow_headless=True,
        )
        try:
            listed = _extract_mcp_result(
                await server.call_tool("list_instances", {"include_headless": True})
            )
            assert {item["socket"] for item in listed} == {str(sock_a), str(sock_b)}

            # Pin to instance A and edit its buffer
            conn_a = _extract_mcp_result(
                await server.call_tool("connect_instance", {"socket": str(sock_a)})
            )
            assert conn_a["socket"] == str(sock_a)
            assert conn_a["connected"] is True

            await server.call_tool(
                "replace_buffer_lines",
                {"start": 0, "end": 1, "lines": ["in instance A"]},
            )

            # Switch to instance B and verify buffer isolation
            conn_b = _extract_mcp_result(
                await server.call_tool("connect_instance", {"socket": str(sock_b)})
            )
            assert conn_b["socket"] == str(sock_b)

            read_b = _extract_mcp_result(await server.call_tool("read_buffer_lines", {}))
            assert read_b["lines"] == [""]

            # Switch back to A and confirm our edit is still there
            await server.call_tool("connect_instance", {"socket": str(sock_a)})
            read_a = _extract_mcp_result(await server.call_tool("read_buffer_lines", {}))
            assert read_a["lines"] == ["in instance A"]
        finally:
            await sessions.aclose()

    try:
        asyncio.run(_run())
    finally:
        _stop_proc(proc_a)
        _stop_proc(proc_b)


def test_windows_and_active_editor_skips_non_editor_splits(tmp_path: Path) -> None:
    code_a = tmp_path / "alpha.py"
    code_b = tmp_path / "beta.py"
    code_a.write_text("x = 1\ny = 2\n", encoding="utf-8")
    code_b.write_text("def main():\n    return 42\n", encoding="utf-8")

    with NvimPyBridge.embed() as agent:
        buf_a = agent.open_file(str(code_a))
        agent.command("vsplit")
        buf_b = agent.open_file(str(code_b))
        agent.raw.current.window.cursor = (2, 4)

        # Open a non-editor split (simulating a :terminal / scratch pane) from buf_b
        agent.command("vnew")
        agent.exec_lua('vim.bo.buftype = "nofile"')
        agent.current_buffer.replace_lines(0, 1, ["terminal output"])

        wins = agent.windows()
        assert len(wins) == 3
        assert sum(1 for w in wins if w.is_current) == 1

        # Current buffer is the nofile pane, but active_editor_window jumps back to buf_b (winnr('#'))!
        assert agent.current_buffer.number not in (buf_a.number, buf_b.number)
        active = agent.active_editor_window()
        assert active.buffer_number == buf_b.number
        assert active.row == 1
        assert active.col == 4
        assert active.line == "    return 42"
        assert active.buftype == ""
        assert active.is_floating is False
        assert agent.active_editor_buffer().number == buf_b.number


def test_mcp_windows_and_active_editor(tmp_path: Path) -> None:
    sample = tmp_path / "script.py"
    sample.write_text("print('hi')\n", encoding="utf-8")

    async def _run() -> None:
        server, sessions = create_server(embed=True)
        try:
            opened = _extract_mcp_result(
                await server.call_tool("open_file", {"path": str(sample)})
            )
            # Open a scratch non-editor split so current window is no longer script.py
            await server.call_tool(
                "exec_lua",
                {"code": 'vim.cmd("vnew"); vim.bo.buftype = "nofile"'},
            )

            wins = _extract_mcp_result(await server.call_tool("list_windows", {}))
            assert len(wins) == 2

            active = _extract_mcp_result(await server.call_tool("get_active_editor", {}))
            assert active["buffer_number"] == opened["number"]
            assert active["line"] == "print('hi')"
        finally:
            await sessions.aclose()

    asyncio.run(_run())


def test_quickfix_and_extmarks(tmp_path: Path) -> None:
    sample = tmp_path / "notes.py"
    sample.write_text("alpha = 1\nbeta = 2\n", encoding="utf-8")

    with NvimPyBridge.embed() as agent:
        buf = agent.open_file(str(sample))

        # Quickfix write & read
        count = agent.set_quickfix(
            [
                {"filename": str(sample), "lnum": 2, "col": 1, "text": "check beta", "type": "W"},
            ],
            title="review",
        )
        assert count == 1
        qf = agent.get_quickfix()
        assert qf["title"] == "review"
        assert len(qf["items"]) == 1
        assert Path(qf["items"][0].filename).resolve() == sample.resolve()
        assert qf["items"][0].lnum == 2
        assert qf["items"][0].text == "check beta"

        # Extmarks highlight + virtual text
        mark_id = buf.set_extmark(
            0,
            0,
            end_row=0,
            end_col=5,
            hl_group="Search",
            virt_text=[[" <- note", "Comment"]],
        )
        assert mark_id > 0

        marks = buf.get_extmarks()
        assert len(marks) == 1
        assert marks[0].id == mark_id
        assert marks[0].hl_group == "Search"
        assert marks[0].end_col == 5
        assert marks[0].virt_text == [[" <- note", "Comment"]]

        buf.clear_extmarks()
        assert buf.get_extmarks() == []


def test_lsp_hover_definition_and_references(tmp_path: Path) -> None:
    sample = tmp_path / "mod.py"
    sample.write_text("def greet():\n    return 'hi'\n\ngreet()\n", encoding="utf-8")

    mock_lsp_lua = """
    local bufnr, target_uri = ...
    local client_id = vim.lsp.start({
      name = "mock_lsp",
      cmd = function(dispatchers)
        local closing = false
        return {
          request = function(method, params, callback)
            if method == "initialize" then
              callback(nil, {
                capabilities = {
                  hoverProvider = true,
                  definitionProvider = true,
                  referencesProvider = true,
                },
              })
            elseif method == "textDocument/hover" then
              callback(nil, {
                contents = { kind = "markdown", value = "```python\\ndef greet() -> str\\n```" },
              })
            elseif method == "textDocument/definition" then
              callback(nil, {
                uri = target_uri,
                range = {
                  start = { line = 0, character = 4 },
                  ["end"] = { line = 0, character = 9 },
                },
              })
            elseif method == "textDocument/references" then
              callback(nil, {
                {
                  uri = target_uri,
                  range = {
                    start = { line = 0, character = 4 },
                    ["end"] = { line = 0, character = 9 },
                  },
                },
                {
                  uri = target_uri,
                  range = {
                    start = { line = 3, character = 0 },
                    ["end"] = { line = 3, character = 5 },
                  },
                },
              })
            elseif method == "shutdown" then
              callback(nil, nil)
            else
              callback(nil, nil)
            end
            return true, 1
          end,
          notify = function(method)
            if method == "exit" then
              closing = true
              dispatchers.on_exit(0, 0)
            end
            return true
          end,
          is_closing = function()
            return closing
          end,
          terminate = function()
            closing = true
          end,
        }
      end,
    }, { bufnr = bufnr })
    return client_id
    """

    with NvimPyBridge.embed() as agent:
        buf = agent.open_file(str(sample))
        uri = agent.exec_lua("return vim.uri_from_fname(...)", str(sample))
        client_id = agent.exec_lua(mock_lsp_lua, buf.number, uri)
        assert client_id is not None

        # Wait briefly for LSP attach
        deadline = time.monotonic() + 3.0
        while not buf.lsp_clients():
            if time.monotonic() > deadline:
                pytest.fail("Mock LSP client failed to attach")
            time.sleep(0.05)

        hovers = buf.lsp_hover(3, 1)
        assert len(hovers) == 1
        assert "def greet()" in hovers[0]["text"]

        defs = buf.lsp_definition(3, 1)
        assert len(defs) == 1
        assert Path(defs[0]["path"]).resolve() == sample.resolve()
        assert defs[0]["start_row"] == 0
        assert defs[0]["start_col"] == 4

        refs = buf.lsp_references(0, 4)
        assert len(refs) == 2
        assert [r["start_row"] for r in refs] == [0, 3]


def test_mcp_quickfix_and_extmarks(tmp_path: Path) -> None:
    sample = tmp_path / "item.py"
    sample.write_text("value = 123\n", encoding="utf-8")

    async def _run() -> None:
        server, sessions = create_server(embed=True)
        try:
            await server.call_tool("open_file", {"path": str(sample)})

            set_qf = _extract_mcp_result(
                await server.call_tool(
                    "set_quickfix",
                    {
                        "items": [{"filename": str(sample), "lnum": 1, "col": 1, "text": "entry"}],
                        "title": "mcp-qf",
                    },
                )
            )
            assert set_qf["count"] == 1

            qf = _extract_mcp_result(await server.call_tool("get_quickfix", {}))
            assert qf["title"] == "mcp-qf"
            assert qf["items"][0]["text"] == "entry"

            ext = _extract_mcp_result(
                await server.call_tool(
                    "set_extmark",
                    {
                        "row": 0,
                        "col": 0,
                        "end_row": 0,
                        "end_col": 5,
                        "hl_group": "IncSearch",
                        "virt_text": [[" tag", "Comment"]],
                    },
                )
            )
            assert ext["id"] > 0

            marks = _extract_mcp_result(await server.call_tool("get_extmarks", {}))
            assert len(marks) == 1
            assert marks[0]["hl_group"] == "IncSearch"

            await server.call_tool("clear_extmarks", {})
            assert _extract_mcp_result(await server.call_tool("get_extmarks", {})) == []
        finally:
            await sessions.aclose()

    asyncio.run(_run())


def test_stale_nvim_env_falls_back_to_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sock_dir = tmp_path / "sockets"
    sock_dir.mkdir()
    live_sock = sock_dir / "nvim.3001.0"
    proc = _spawn_listening_nvim(live_sock, tmp_path)
    try:
        # Simulate stale $NVIM inherited from an older closed Neovim session
        monkeypatch.setenv("NVIM", str(tmp_path / "nvim.dead.0"))
        monkeypatch.delenv("NVIM_PYBRIDGE_SOCKET", raising=False)

        resolved = resolve_socket(search_dirs=[sock_dir], allow_headless=True)
        assert resolved == str(live_sock)
    finally:
        _stop_proc(proc)


def test_open_buffer_creates_named_unsaved_buffer_e37_safe_and_reuses_editor_window(
    tmp_path: Path,
) -> None:
    existing = tmp_path / "app.py"
    existing.write_text("x = 1\n", encoding="utf-8")
    new_doc = tmp_path / "INSTRUCTION.md"

    with NvimPyBridge.embed() as agent:
        agent.command(f"cd {tmp_path}")
        buf_app = agent.open_file(str(existing))
        # Make app.py modified (unsaved) to prove open_buffer avoids E37
        buf_app.replace_lines(0, 1, ["x = 2"])
        assert buf_app.modified is True

        # Open a simulated chat split (normal buftype, excluded by name) and focus it
        chat_buf = agent.raw.api.create_buf(False, True)
        agent.raw.api.buf_set_name(chat_buf, "plugger_chat")
        agent.command("vsplit")
        agent.raw.api.win_set_buf(0, chat_buf)
        assert len(agent.windows()) == 2

        # Open relative path 'INSTRUCTION.md' -> resolves against Neovim CWD (tmp_path),
        # reuses app.py's window (skipping plugger_chat), populates content without saving!
        handle = agent.open_buffer(
            "INSTRUCTION.md",
            content="# Instructions\n\nStep 1: Run tests",
            reuse_editor_window=True,
            exclude_buffers=["plugger_chat"],
        )

        assert len(agent.windows()) == 2
        assert Path(handle.name).resolve() == new_doc.resolve()
        assert not new_doc.exists()
        assert handle.modified is True
        assert handle.filetype == "markdown"
        assert handle.read_lines() == ["# Instructions", "", "Step 1: Run tests"]
        # app.py remains safely preserved as a hidden modified buffer
        assert agent.buffer(buf_app.number).read_lines() == ["x = 2"]


def test_mcp_open_buffer_creates_named_unsaved_buffer(tmp_path: Path) -> None:
    new_doc = tmp_path / "NOTES.md"

    async def _run() -> None:
        server, sessions = create_server(embed=True)
        try:
            res = _extract_mcp_result(
                await server.call_tool(
                    "open_buffer",
                    {
                        "path": "NOTES.md",
                        "base_dir": str(tmp_path),
                        "content": "# Notes\nHello",
                    },
                )
            )
            assert Path(res["name"]).resolve() == new_doc.resolve()
            assert res["modified"] is True
            assert res["exists_on_disk"] is False
            assert res["saved"] is False
            assert res["filetype"] == "markdown"
            assert not new_doc.exists()

            lines = _extract_mcp_result(await server.call_tool("read_buffer_lines", {}))
            assert lines["lines"] == ["# Notes", "Hello"]
        finally:
            await sessions.aclose()

    asyncio.run(_run())


def test_apply_edits_multi_buffer_atomic_validation_undo_and_bottom_up(
    tmp_path: Path,
) -> None:
    file_a = tmp_path / "a.py"
    file_b = tmp_path / "b.py"
    file_a.write_text("line0\nline1\nline2\nline3\n", encoding="utf-8")
    file_b.write_text("def old_name():\n    return 1\n", encoding="utf-8")

    with NvimPyBridge.embed() as agent:
        buf_a = agent.open_file(str(file_a))
        agent.command("vsplit")
        buf_b = agent.open_file(str(file_b))

        # 1. Atomic rollback guarantee: if edit #2 is out of bounds, edit #1 MUST NOT apply!
        with pytest.raises(Exception):
            agent.apply_edits(
                [
                    {"buffer": buf_a.number, "start_row": 0, "end_row": 1, "lines": ["CHANGED"]},
                    {"buffer": buf_b.number, "start_row": 0, "end_row": 99, "lines": ["BAD"]},
                ]
            )
        assert buf_a.read_lines() == ["line0", "line1", "line2", "line3"]
        assert buf_a.modified is False
        assert buf_b.modified is False

        # 2. Multi-edit same buffer (bottom-up preserves coordinates!) + second buffer text edit
        res = agent.apply_edits(
            [
                {"buffer": "a.py", "start_row": 0, "end_row": 1, "lines": ["TOP_A", "TOP_B"]},
                {"buffer": "a.py", "start_row": 3, "end_row": 4, "lines": ["BOTTOM"]},
                {
                    "buffer": "b.py",
                    "start_row": 0,
                    "start_col": 4,
                    "end_row": 0,
                    "end_col": 12,
                    "replacement": ["new_name"],
                },
            ]
        )
        assert res["applied"] is True
        assert res["edit_count"] == 3
        assert res["buffer_count"] == 2
        assert res["saved"] is False
        assert buf_a.read_lines() == ["TOP_A", "TOP_B", "line1", "line2", "BOTTOM"]
        assert buf_b.read_lines() == ["def new_name():", "    return 1"]
        # Files on disk MUST remain untouched!
        assert file_a.read_text(encoding="utf-8").startswith("line0\n")
        assert "old_name" in file_b.read_text(encoding="utf-8")

        # 3. Single undo on each buffer reverts the entire batch cleanly
        buf_a.undo(1)
        buf_b.undo(1)
        assert buf_a.read_lines() == ["line0", "line1", "line2", "line3"]
        assert buf_b.read_lines() == ["def old_name():", "    return 1"]


def test_lsp_code_actions_list_resolve_and_apply_in_memory(tmp_path: Path) -> None:
    sample = tmp_path / "fixme.py"
    sample.write_text("import unused_mod\nx = 1\n", encoding="utf-8")

    # Start an in-process mock Lua LSP server inside headless Neovim supporting
    # textDocument/codeAction + codeAction/resolve!
    _START_MOCK_LSP = """
    local bufnr = ...
    local uri = vim.uri_from_bufnr(bufnr)
    local client_id = vim.lsp.start({
      name = "mock_code_action_lsp",
      cmd = function(dispatchers)
        local closing = false
        return {
          request = function(method, params, callback)
            if method == "initialize" then
              callback(nil, {
                capabilities = {
                  codeActionProvider = {
                    codeActionKinds = { "quickfix", "source.organizeImports" },
                    resolveProvider = true,
                  },
                },
              })
              return true, 1
            elseif method == "textDocument/codeAction" then
              callback(nil, {
                {
                  title = "Remove unused import",
                  kind = "quickfix",
                  isPreferred = true,
                  -- Lazy edit resolved via codeAction/resolve!
                  data = { action_id = "remove_unused" },
                },
              })
              return true, 2
            elseif method == "codeAction/resolve" then
              local resolved = vim.deepcopy(params)
              resolved.edit = {
                changes = {
                  [uri] = {
                    {
                      range = {
                        start = { line = 0, character = 0 },
                        ["end"] = { line = 1, character = 0 },
                      },
                      newText = "",
                    },
                  },
                },
              }
              callback(nil, resolved)
              return true, 3
            elseif method == "shutdown" then
              callback(nil, nil)
              return true, 4
            end
            callback(nil, nil)
            return true, 5
          end,
          notify = function() return true end,
          is_closing = function() return closing end,
          terminate = function() closing = true end,
        }
      end,
    }, { bufnr = bufnr })
    vim.wait(2000, function()
      return #vim.lsp.get_clients({ bufnr = bufnr }) > 0
    end, 20)
    return client_id
    """

    with NvimPyBridge.embed() as agent:
        buf = agent.open_file(str(sample))
        client_id = agent.exec_lua(_START_MOCK_LSP, buf.number)
        assert client_id

        actions = buf.lsp_code_actions(0, 0, only=["quickfix"])
        assert len(actions) == 1
        assert actions[0]["title"] == "Remove unused import"
        assert actions[0]["kind"] == "quickfix"
        assert actions[0]["is_preferred"] is True

        applied = buf.apply_lsp_code_action(0, 0, title="unused import")
        assert applied["applied"] is True
        assert applied["title"] == "Remove unused import"
        assert applied["saved"] is False
        assert buf.read_lines() == ["x = 1"]
        assert buf.modified is True
        # File on disk MUST remain untouched!
        assert "import unused_mod" in sample.read_text(encoding="utf-8")

        # Single undo restores the deleted import line cleanly
        buf.undo(1)
        assert buf.read_lines() == ["import unused_mod", "x = 1"]


def test_mcp_apply_edits_tool(tmp_path: Path) -> None:
    f1 = tmp_path / "one.txt"
    f2 = tmp_path / "two.txt"
    f1.write_text("alpha\n", encoding="utf-8")
    f2.write_text("beta\n", encoding="utf-8")

    async def _run() -> None:
        server, sessions = create_server(embed=True)
        try:
            await server.call_tool("open_file", {"path": str(f1)})
            await server.call_tool("exec_lua", {"code": "vim.cmd('vsplit')"})
            await server.call_tool("open_file", {"path": str(f2)})

            res = _extract_mcp_result(
                await server.call_tool(
                    "apply_edits",
                    {
                        "edits": [
                            {"buffer": "one.txt", "start_row": 0, "end_row": 1, "lines": ["ALPHA"]},
                            {"buffer": "two.txt", "start_row": 0, "end_row": 1, "lines": ["BETA"]},
                        ]
                    },
                )
            )
            assert res["applied"] is True
            assert res["buffer_count"] == 2
            assert res["saved"] is False
        finally:
            await sessions.aclose()

    asyncio.run(_run())


def test_neovim_checkhealth_module() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    with NvimPyBridge.embed() as agent:
        report = agent.exec_lua(
            """
            local root = ...
            vim.opt.rtp:append(root)
            local events = {}
            local orig = {
              start = vim.health.start,
              ok = vim.health.ok,
              warn = vim.health.warn,
              error = vim.health.error,
              info = vim.health.info,
            }
            for kind, _ in pairs(orig) do
              vim.health[kind] = function(msg, advice)
                table.insert(events, { kind = kind, msg = msg, advice = advice })
              end
            end
            local ok, err = pcall(function()
              require("nvim-pybridge.health").check()
            end)
            for kind, fn in pairs(orig) do
              vim.health[kind] = fn
            end
            assert(ok, tostring(err))
            return events
            """,
            str(repo_root),
        )

    kinds = [e["kind"] for e in report]
    msgs = [e["msg"] for e in report]
    assert "error" not in kinds, f"Unexpected health errors: {report}"
    assert any(e["kind"] == "start" and e["msg"] == "nvim-pybridge" for e in report)
    assert any(e["kind"] == "ok" and "Neovim " in e["msg"] for e in report)
    assert any(e["kind"] == "ok" and "nvim-pybridge-mcp" in e["msg"] for e in report)
    assert any("Plugin root:" in m for m in msgs)
