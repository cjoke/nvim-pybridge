"""nvim-agent: Python library and MCP server for interacting with Neovim via pynvim."""

from nvim_agent.buffers import BufferHandle, BufferInfo, ExtmarkInfo, TreesitterCapture, UndoInfo
from nvim_agent.client import (
    CursorContext,
    NvimAgent,
    QuickfixItem,
    RegisterContent,
    VisualSelection,
    WindowInfo,
)
from nvim_agent.discovery import (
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
    "NvimAgent",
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
