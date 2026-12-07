"""Workspace initialization and optional MCP client configuration generator."""

from __future__ import annotations

import importlib.resources
import json
from pathlib import Path
from typing import Any

SUPPORTED_CLIENTS = ("none", "claude", "cursor", "codex", "gemini", "all")


def load_template_text(relative_path: str) -> str:
    """Read a bundled template file from bookforge.templates."""
    parts = relative_path.split("/")
    ref = importlib.resources.files("bookforge.templates")
    for part in parts:
        ref = ref.joinpath(part)
    return ref.read_text(encoding="utf-8")


def init_workspace(
    workspace_dir: str | Path,
    client_preset: str = "none",
    overwrite: bool = False,
) -> dict[str, Any]:
    """Initialize a BookForge workspace with config, workflow guide, and optional MCP client configs."""
    target = client_preset.strip().lower()
    if target not in SUPPORTED_CLIENTS:
        raise ValueError(
            f"Unsupported client_preset '{client_preset}'. Choose from: {', '.join(SUPPORTED_CLIENTS)}"
        )

    root = Path(workspace_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    (root / "books").mkdir(exist_ok=True)

    created_files: list[str] = []
    skipped_files: list[str] = []

    def _write(rel_path: str, content: str) -> None:
        dest = root / rel_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists() and not overwrite:
            skipped_files.append(str(dest))
            return
        dest.write_text(content, encoding="utf-8")
        created_files.append(str(dest))

    _write("WORKFLOW.md", load_template_text("workflow_guide.md"))

    config_template = {
        "schema_version": "1.0",
        "workspace_dir": str(root),
        "default_target_lang": "zh-CN",
        "mqm_threshold": 90.0,
        "max_retries": 2,
        "default_chunk_tokens": 1800,
    }
    _write(
        "bookforge.config.json",
        json.dumps(config_template, ensure_ascii=False, indent=2) + "\n",
    )

    mcp_entry = {
        "command": "uvx",
        "args": ["bookforge-mcp", "--workspace", str(root)],
    }

    targets: list[str]
    if target == "none":
        targets = []
    elif target == "all":
        targets = ["claude", "cursor", "codex", "gemini"]
    else:
        targets = [target]

    if "claude" in targets:
        _write(
            ".mcp.json",
            json.dumps({"mcpServers": {"bookforge": mcp_entry}}, ensure_ascii=False, indent=2)
            + "\n",
        )

    if "cursor" in targets:
        _write(
            ".cursor/mcp.json",
            json.dumps({"mcpServers": {"bookforge": mcp_entry}}, ensure_ascii=False, indent=2)
            + "\n",
        )

    if "codex" in targets:
        codex_toml = (
            "# BookForge MCP Server configuration for Codex CLI\n"
            "[mcp_servers.bookforge]\n"
            'command = "uvx"\n'
            f'args = ["bookforge-mcp", "--workspace", "{root.as_posix()}"]\n'
        )
        _write(".codex/bookforge.toml", codex_toml)

    if "gemini" in targets:
        _write(
            ".gemini/settings.json",
            json.dumps({"mcpServers": {"bookforge": mcp_entry}}, ensure_ascii=False, indent=2)
            + "\n",
        )

    return {
        "workspace_dir": str(root),
        "client_preset": target,
        "created_files": created_files,
        "skipped_files": skipped_files,
    }
