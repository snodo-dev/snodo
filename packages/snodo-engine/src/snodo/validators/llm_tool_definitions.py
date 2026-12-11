"""OpenAI-format definitions for the validator read-only tools."""

from typing import Any, Dict, List, Set


@staticmethod
def build_tool_definitions(tool_names: Set[str]) -> List[Dict[str, Any]]:
    """Build definitions for exactly the declared read-only tools.

    Build OpenAI-format tool definitions for exactly the declared tools.
    Never returns the full set — only the tools in *tool_names* that
    are in the fixed read-only allowlist.
    """
    all_defs = {
        "read_diff_between_refs": {
            "type": "function", "function": {
                "name": "read_diff_between_refs",
                "description": "Read git diff between two refs (e.g. HEAD~1..HEAD)",
                "parameters": {"type": "object", "properties": {
                    "ref1": {"type": "string", "description": "First ref, e.g. HEAD~1"},
                    "ref2": {"type": "string", "description": "Second ref, e.g. HEAD"},
                }, "required": ["ref1", "ref2"]},
            },
        },
        "git_show": {
            "type": "function", "function": {
                "name": "git_show", "description": "Read a file's content at a specific git ref",
                "parameters": {"type": "object", "properties": {
                    "ref": {"type": "string", "description": "Git ref, e.g. HEAD, main"},
                    "path": {"type": "string", "description": "File path relative to project root"},
                }, "required": ["ref", "path"]},
            },
        },
        "git_log": {
            "type": "function", "function": {
                "name": "git_log", "description": "Read recent commits in oneline format",
                "parameters": {"type": "object", "properties": {
                    "n": {"type": "integer", "description": "Number of commits", "default": 5},
                }},
            },
        },
        "read_file": {
            "type": "function", "function": {
                "name": "read_file", "description": "Read full file content",
                "parameters": {"type": "object", "properties": {
                    "path": {"type": "string", "description": "File path relative to project root"},
                }, "required": ["path"]},
            },
        },
        "read_file_lines": {
            "type": "function", "function": {
                "name": "read_file_lines", "description": "Read a line range from a file (1-indexed, inclusive)",
                "parameters": {"type": "object", "properties": {
                    "path": {"type": "string", "description": "File path relative to project root"},
                    "start": {"type": "integer", "description": "First line number (1-indexed)"},
                    "end": {"type": "integer", "description": "Last line number (1-indexed, inclusive)"},
                }, "required": ["path", "start", "end"]},
            },
        },
        "list_files": {
            "type": "function", "function": {
                "name": "list_files", "description": "List files and directories in a directory",
                "parameters": {"type": "object", "properties": {
                    "directory": {"type": "string", "description": "Directory path", "default": "."},
                }},
            },
        },
        "summarize_directory": {
            "type": "function", "function": {
                "name": "summarize_directory",
                "description": (
                    "Summarize a directory of documents in one call: one "
                    "compact record per file with its path, its heading "
                    "title, and the leading \"Key: value\" lines before the "
                    "first subheading. Does not read document bodies — open "
                    "the few records that matter with read_file. Use this "
                    "instead of listing a directory and reading every file "
                    "to discover which ones are relevant. The result is "
                    "bounded and states when it was truncated."
                ),
                "parameters": {"type": "object", "properties": {
                    "directory": {"type": "string", "description": "Directory path", "default": "."},
                }},
            },
        },
    }
    return [all_defs[name] for name in tool_names if name in all_defs]

