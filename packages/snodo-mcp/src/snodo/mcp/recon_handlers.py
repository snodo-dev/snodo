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
        recon_models = recon_cfg.get("models", [])
        recon_default_n = recon_cfg.get("num_agents", 1)
        from snodo.recon_settings import resolve_recon_settings
        settings = resolve_recon_settings(config)
        max_tool_turns = settings["max_tool_turns"]
        max_tokens = settings["max_tokens"]
        deadline_seconds = settings["deadline_seconds"]

        agents, agent_count_notice = resolve_recon_agents_with_notice(
            requested_n=num_agents,
            recon_models=recon_models,
            recon_default_n=recon_default_n,
            explicit_agents=explicit_agents if isinstance(explicit_agents, list) and explicit_agents else None,
        )

        model_choice = None
        selection = None
        candidates = []
        if not (isinstance(explicit_agents, list) and explicit_agents) and len(agents) == 1 and len(agents[0]) > 1:
            try:
                from pathlib import Path
                from snodo.protocols import load_protocol
                protocol = load_protocol(Path(self.project_root) / ".snodo" / "protocol.yml")
                selection = protocol.model_selection if protocol else None
            except Exception:
                selection = None
            if selection and selection.selector == "jev" and "recon" in selection.applied_to:
                candidates = [model for model in agents[0] if "luna" not in model.lower()]
                if len(candidates) > 1:
                    try:
                        from snodo_validator_tool_jev.selector import choose_model
                    except ImportError:
                        import sys
                        print("\033[33mWarning: Jev model chooser is unavailable; using the first configured recon model.\033[0m", file=sys.stderr)
                    else:
                        model_choice = choose_model(candidates, selection.objective, query)
                        if model_choice.decided_by == "default":
                            import sys
                            print("\033[33mWarning: Jev model selection used its default; using the first configured recon model.\033[0m", file=sys.stderr)
                        elif model_choice.model in agents[0]:
                            agents[0] = [model_choice.model] + [m for m in agents[0] if m != model_choice.model]

        mgr = ReconManager(self.project_root)
        try:
            recon_id = mgr.submit(
                query, paths, agents,
                max_tool_turns=max_tool_turns, max_tokens=max_tokens,
                deadline_seconds=deadline_seconds,
            )
        except ReconError as e:
            raise MCPError(str(e)) from e

        if selection and getattr(selection, "scorer", "off") == "shadow" and model_choice is not None:
            try:
                from datetime import datetime, timezone
                from snodo.infrastructure.model_history import get_model_history
                from snodo.infrastructure.model_scorer import score_models
                from snodo.infrastructure.model_selection_shadow import append_record

                stats = get_model_history(self.project_root, activity="recon", models=candidates)
                scored = score_models(stats, candidates, selection.objective)
                append_record({
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "activity": "recon",
                    "subject_id": recon_id,
                    "objective": selection.objective,
                    "candidates": candidates,
                    "jev_pick": model_choice.model,
                    "jev_probability": model_choice.probability,
                    "jev_decided_by": model_choice.decided_by,
                    "scorer_pick": scored.pick,
                    "scorer_abstained": scored.abstained,
                    "scorer_reason": scored.reason,
                }, Path(self.project_root) / ".snodo" / "model_selection_shadow.jsonl")
            except Exception:
                import sys
                print("\033[33mWarning: shadow model scoring failed; recon selection is unchanged.\033[0m", file=sys.stderr)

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
