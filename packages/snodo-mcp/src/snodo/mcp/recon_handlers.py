"""Recon tool handlers for the MCP server.

FILE: snodo/mcp/recon_handlers.py

Mirrors JobToolHandler / ModelToolHandler pattern.
"""

from typing import Any, Dict


class ReconToolHandler:
    """Handles recon, get_recon_status, and get_recon_results tool calls."""

    def __init__(self, project_root: str):
        self.project_root = project_root

    def handle_recon(self, arguments: Dict[str, Any]) -> dict:
        """Dispatch a read-only exploration query to one or more agents.

        Returns a recon_id immediately.
        """
        from snodo.mcp.server import MCPError

        query = arguments.get("query", "")
        if not query:
            raise MCPError("recon requires query")
        paths = arguments.get("paths", ["./"])
        if not isinstance(paths, list) or not paths:
            raise MCPError("recon requires paths (non-empty list)")

        explicit_agents = arguments.get("agents")
        num_agents = arguments.get("num_agents")

        from snodo.recon import (
            ReconManager,
            ReconError,
            resolve_recon_agents_with_notice,
        )
        from snodo.config import ConfigManager

        config = ConfigManager().load()
        recon_cfg = config.get("llm", {}).get("recon", {})
        from snodo.infrastructure.config import ReconConfig
        recon_models = ReconConfig.model_validate(recon_cfg).model_names()
        recon_default_n = recon_cfg.get("num_agents", 1)
        from snodo.recon_settings import (
            optional_reasoning_effort_kwargs, resolve_recon_settings,
        )
        settings = resolve_recon_settings(config)
        max_tool_turns = settings["max_tool_turns"]
        max_tokens = settings["max_tokens"]
        deadline_seconds = settings["deadline_seconds"]

        agents, agent_count_notice = resolve_recon_agents_with_notice(
            requested_n=num_agents,
            recon_models=recon_models,
            recon_default_n=recon_default_n,
            explicit_agents=explicit_agents if isinstance(explicit_agents, list) and explicit_agents else None,
            warn_unused=False,
        )

        from snodo.recon_model_selection import select_recon_model, record_recon_shadow
        selection_metadata = select_recon_model(
            self.project_root, query, agents,
            explicit_agents=isinstance(explicit_agents, list) and bool(explicit_agents),
            recon_pool=recon_models,
        )
        if not (isinstance(explicit_agents, list) and explicit_agents) and not selection_metadata.get("fanout_ranked"):
            n = num_agents or recon_default_n or 1
            if len(recon_models) > n and len(agents) > 1:
                from snodo.recon import _warn
                _warn(
                    f"num_agents={n} uses the first {n} recon model(s); unused: "
                    f"{', '.join(recon_models[n:])}. Use num_agents=1 to try the whole list in order."
                )

        mgr = ReconManager(self.project_root)
        try:
            submit_kwargs = {
                "max_tool_turns": max_tool_turns,
                "max_tokens": max_tokens,
                "deadline_seconds": deadline_seconds,
            }
            submit_kwargs.update(optional_reasoning_effort_kwargs(
                mgr.submit, settings.get("reasoning_effort"),
            ))
            recon_id = mgr.submit(query, paths, agents, **submit_kwargs)
        except ReconError as e:
            raise MCPError(str(e)) from e

        record_recon_shadow(self.project_root, recon_id, selection_metadata)

        return {
            "recon_id": recon_id,
            "status": "running",
            "agents": [lane[0] for lane in agents],
            "agent_count": len(agents),
            "agent_count_notice": agent_count_notice,
            "failover": {lane[0]: lane for lane in agents if len(lane) > 1},
            "query": query,
        }

    def handle_get_recon_status(self, arguments: Dict[str, Any]) -> dict:
        """Get the status of a recon query."""
        from snodo.mcp.server import MCPError

        recon_id = arguments.get("recon_id", "")
        if not recon_id:
            raise MCPError("get_recon_status requires recon_id")

        from snodo.recon import ReconManager, ReconError

        mgr = ReconManager(self.project_root)
        try:
            return mgr.get_status(recon_id)
        except ReconError as e:
            raise MCPError(str(e)) from e

    def handle_get_recon_results(self, arguments: Dict[str, Any]) -> dict:
        """Get the raw results of a completed recon query."""
        from snodo.mcp.server import MCPError

        recon_id = arguments.get("recon_id", "")
        if not recon_id:
            raise MCPError("get_recon_results requires recon_id")

        from snodo.recon import ReconManager, ReconError

        mgr = ReconManager(self.project_root)
        try:
            return mgr.get_results(recon_id)
        except ReconError as e:
            raise MCPError(str(e)) from e

    def tool_handlers(self) -> dict:
        return {
            "recon": self.handle_recon,
            "get_recon_status": self.handle_get_recon_status,
            "get_recon_results": self.handle_get_recon_results,
        }
