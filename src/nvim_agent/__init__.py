"""nvim-agent: Python library and MCP server for interacting with Neovim via pynvim."""

from nvim_agent.buffers import BufferHandle, BufferInfo, TreesitterCapture, UndoInfo
from nvim_agent.client import CursorContext, NvimAgent, RegisterContent, VisualSelection

__all__ = [
    "BufferHandle",
    "BufferInfo",
    "CursorContext",
    "NvimAgent",
    "RegisterContent",
    "TreesitterCapture",
    "UndoInfo",
    "VisualSelection",
]
