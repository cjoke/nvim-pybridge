"""Safe auto-discovery and disambiguation of live Neovim RPC sockets."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import getpass
import os
from pathlib import Path
import socket
import stat
from typing import Any, Sequence

import pynvim


_LUA_INSPECT_INSTANCE = """
local bufs = {}
for _, b in ipairs(vim.api.nvim_list_bufs()) do
  if vim.bo[b].buflisted then
    local name = vim.api.nvim_buf_get_name(b)
    if name ~= "" then
      bufs[#bufs + 1] = name
    end
  end
end
return {
  pid = vim.fn.getpid(),
  cwd = vim.fn.getcwd(),
  has_ui = #vim.api.nvim_list_uis() > 0,
  current_buffer = vim.api.nvim_buf_get_name(0),
  buffers = bufs,
}
"""


class NvimDiscoveryError(RuntimeError):
    """Base error raised when auto-discovering a Neovim instance fails."""


class AmbiguousNvimInstanceError(NvimDiscoveryError):
    """Raised when multiple live Neovim instances match and selection is required."""

    def __init__(self, instances: Sequence[NvimInstance]) -> None:
        self.instances = list(instances)
        lines = [
            "Multiple live Neovim instances found; refusing to guess. "
            "Call `connect_instance(socket)` or set NVIM_PYBRIDGE_SOCKET / --socket:",
        ]
        for inst in self.instances:
            buf_label = inst.current_buffer or "[No Name]"
            lines.append(
                f"  - socket={inst.socket} pid={inst.pid} cwd={inst.cwd} buffer={buf_label}"
            )
        super().__init__("\n".join(lines))


@dataclass(frozen=True)
class NvimInstance:
    """Metadata describing a live Neovim RPC server instance."""

    socket: str
    pid: int
    cwd: str
    has_ui: bool
    current_buffer: str
    buffers: list[str]

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return asdict(self)


def _is_owned_unix_socket(path: Path, uid: int) -> bool:
    try:
        st = path.stat()
    except OSError:
        return False
    return stat.S_ISSOCK(st.st_mode) and st.st_uid == uid


def _probe_unix_socket(path: str, timeout: float = 0.25) -> bool:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(path)
        return True
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def _default_search_roots() -> list[Path]:
    roots: list[Path] = []
    uid = os.getuid()

    xdg_runtime = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_runtime:
        roots.append(Path(xdg_runtime))
    else:
        roots.append(Path(f"/run/user/{uid}"))

    tmpdir = os.environ.get("TMPDIR")
    if tmpdir:
        roots.append(Path(tmpdir))
    roots.append(Path("/tmp"))

    seen: set[str] = set()
    unique: list[Path] = []
    for root in roots:
        key = str(root)
        if key not in seen and root.is_dir():
            seen.add(key)
            unique.append(root)
    return unique


def _candidate_socket_paths(search_dirs: Sequence[str | Path] | None = None) -> list[str]:
    uid = os.getuid()
    user = getpass.getuser()
    roots = (
        [Path(d) for d in search_dirs if Path(d).is_dir()]
        if search_dirs is not None
        else _default_search_roots()
    )

    candidates: list[Path] = []
    for root in roots:
        try:
            for entry in root.iterdir():
                name = entry.name
                if name.startswith("nvim") and _is_owned_unix_socket(entry, uid):
                    candidates.append(entry)
                elif name == f"nvim.{user}" and entry.is_dir():
                    # Nested Neovim temp dirs: <tmp>/nvim.<user>/<rand>/nvim.<pid>.0
                    for nested in entry.glob("*/nvim*"):
                        if _is_owned_unix_socket(nested, uid):
                            candidates.append(nested)
        except OSError:
            continue

    seen: set[str] = set()
    result: list[str] = []
    for path in candidates:
        resolved = os.path.realpath(path)
        if resolved not in seen:
            seen.add(resolved)
            result.append(str(path))
    return sorted(result)


def inspect_socket(path: str, *, timeout: float = 0.25) -> NvimInstance | None:
    """Probe a single Unix socket and return its NvimInstance metadata if alive."""
    if not _probe_unix_socket(path, timeout=timeout):
        return None

    nvim = None
    try:
        nvim = pynvim.attach("socket", path=path)
        data = nvim.exec_lua(_LUA_INSPECT_INSTANCE)
        return NvimInstance(
            socket=path,
            pid=int(data["pid"]),
            cwd=str(data["cwd"]),
            has_ui=bool(data["has_ui"]),
            current_buffer=str(data.get("current_buffer") or ""),
            buffers=list(data.get("buffers") or []),
        )
    except Exception:
        return None
    finally:
        if nvim is not None:
            try:
                nvim.close()
            except Exception:
                pass


def discover_instances(
    *,
    search_dirs: Sequence[str | Path] | None = None,
    include_headless: bool = True,
) -> list[NvimInstance]:
    """Discover all live, user-owned Neovim instances reachable via Unix sockets."""
    instances: list[NvimInstance] = []
    for sock_path in _candidate_socket_paths(search_dirs=search_dirs):
        inst = inspect_socket(sock_path)
        if inst is None:
            continue
        if not include_headless and not inst.has_ui:
            continue
        instances.append(inst)

    # Sort UI instances first, then by PID descending (most recently started first).
    instances.sort(key=lambda i: (not i.has_ui, -i.pid))
    return instances


def _path_is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _filter_by_cwd(instances: Sequence[NvimInstance], cwd: str) -> list[NvimInstance]:
    target = Path(cwd).expanduser().resolve()

    # 1. Exact CWD match
    exact = [i for i in instances if Path(i.cwd).resolve() == target]
    if len(exact) == 1:
        return exact

    # 2. Ancestor/descendant CWD match or open buffer located inside target
    related: list[NvimInstance] = []
    for inst in instances:
        inst_cwd = Path(inst.cwd).resolve()
        if _path_is_within(target, inst_cwd) or _path_is_within(inst_cwd, target):
            related.append(inst)
            continue
        if any(_path_is_within(Path(b).resolve(), target) for b in inst.buffers if b):
            related.append(inst)

    if len(related) == 1:
        return related
    return list(instances)


def resolve_socket(
    *,
    socket_path: str | None = None,
    cwd: str | None = None,
    search_dirs: Sequence[str | Path] | None = None,
    allow_headless: bool = False,
) -> str:
    """Resolve the target Neovim socket path using safe precedence rules.

    Precedence:
    1. Explicit `socket_path`
    2. `NVIM_PYBRIDGE_SOCKET` environment variable
    3. `NVIM` environment variable (automatically set inside Neovim's `:terminal`)
    4. Safe auto-discovery:
       - Prefers UI-attached Neovim instances over headless ones.
       - Connects transparently if 1 instance exists, or if 1 uniquely matches `cwd`.
       - Raises `AmbiguousNvimInstanceError` instead of guessing across multiple matches.
    """
    explicit = socket_path or os.environ.get("NVIM_PYBRIDGE_SOCKET")
    if explicit:
        return explicit

    env_nvim = os.environ.get("NVIM")
    if env_nvim and _probe_unix_socket(env_nvim):
        return env_nvim

    all_instances = discover_instances(search_dirs=search_dirs, include_headless=True)
    ui_instances = [i for i in all_instances if i.has_ui]

    candidates = ui_instances if ui_instances else (all_instances if allow_headless else [])

    if not candidates:
        if all_instances and not allow_headless:
            raise NvimDiscoveryError(
                f"No interactive UI Neovim instances found ({len(all_instances)} headless "
                "instance(s) ignored). Start `nvim`, pass `--socket`, or use `connect_instance`."
            )
        raise NvimDiscoveryError(
            "No live Neovim instances found. Start `nvim` in a terminal, set "
            "NVIM_PYBRIDGE_SOCKET, or launch with `--embed`."
        )

    if len(candidates) == 1:
        return candidates[0].socket

    match_cwd = cwd or os.getcwd()
    narrowed = _filter_by_cwd(candidates, match_cwd)
    if len(narrowed) == 1:
        return narrowed[0].socket

    raise AmbiguousNvimInstanceError(narrowed)
