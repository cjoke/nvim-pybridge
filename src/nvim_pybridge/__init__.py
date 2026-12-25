"""nvim-pybridge: Python library and MCP server for interacting with Neovim via pynvim."""

from nvim_pybridge.buffers import BufferHandle, BufferInfo, ExtmarkInfo, TreesitterCapture, UndoInfo
from nvim_pybridge.client import (
    CursorContext,
    NvimPyBridge,
    QuickfixItem,
    RegisterContent,
    VisualSelection,
    WindowInfo,
)
from nvim_pybridge.discovery import (
    AmbiguousNvimInstanceError,
    NvimDiscoveryError,
    NvimInstance,
    discover_instances,
    inspect_socket,
    resolve_socket,
)

__all__ = [
    "AmbiguousNvimInstanceError",
    "BufferHandle",
    "BufferInfo",
    "CursorContext",
    "ExtmarkInfo",
    "NvimPyBridge",
    "NvimDiscoveryError",
    "NvimInstance",
    "QuickfixItem",
    "RegisterContent",
    "TreesitterCapture",
    "UndoInfo",
    "VisualSelection",
    "WindowInfo",
    "discover_instances",
    "inspect_socket",
    "resolve_socket",
]
