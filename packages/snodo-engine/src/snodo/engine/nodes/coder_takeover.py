"""Shared coder replacement for authorized overrides and provider takeover."""


def respawn_coder(builder, new_model):
    """Replace the coder using the configured adapter settings."""
    self = builder
    from snodo.coders import (
        resolve_adapter_class,
        resolve_coder_name,
    )
    from snodo.coders.inert_settings import (
        explicit_coder_settings,
        report_inert_coder_settings,
    )
    from snodo.infrastructure.config import load_llm_config

    llm_cfg = load_llm_config()
    initial_mode = self.protocol.get_mode(self.protocol.initial_mode)
    mode_coder_config = getattr(initial_mode, "coder_config", {}) or {}
    adapter_cls = resolve_adapter_class(new_model)
    if "reasoning_effort" in mode_coder_config:
        reasoning_effort = mode_coder_config["reasoning_effort"]
    else:
        reasoning_effort = getattr(
            self.coder, "reasoning_effort", llm_cfg.coder.reasoning_effort,
        )
    fresh_kwargs = {
        "model": new_model,
        "max_tokens": llm_cfg.coder.max_tokens,
        "max_tool_turns": llm_cfg.coder.max_tool_turns,
        "timeout_seconds": llm_cfg.coder.timeout_seconds,
        "silence_timeout_seconds": llm_cfg.coder.silence_timeout_seconds,
        "workspace_mcp": self.workspace_mcp,
    }
    if reasoning_effort is not None:
        fresh_kwargs["reasoning_effort"] = reasoning_effort
    fresh_coder = adapter_cls(**fresh_kwargs)
    # An override can select a coder for which old-coder settings are inert;
    # report that at selection time, not after its next halt (#311).
    report_inert_coder_settings(
        resolve_coder_name(model=new_model),
        explicit_coder_settings(llm_cfg.coder, mode_coder_config),
        adapter=fresh_coder,
    )
    if hasattr(fresh_coder, "_job_id") and self._job_id:
        fresh_coder._job_id = self._job_id

    old_model = getattr(self.coder, "model", "")
    self.coder = fresh_coder
    self._completion_fn = getattr(fresh_coder, "_completion_fn", None) or \
                          getattr(fresh_coder, "completion_fn", None)
    self._default_model = new_model

    if self._completion_fn is not None:
        self._validator_runner._completion_fn = self._completion_fn

    self._audit("coder_respawned", {
        "op": "coder_respawned",
        "old_model": old_model,
        "new_model": new_model,
    })
