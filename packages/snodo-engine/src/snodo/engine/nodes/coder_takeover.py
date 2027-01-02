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
        "sandboxed": llm_cfg.coder.sandboxed,
    }
    if reasoning_effort is not None:
        fresh_kwargs["reasoning_effort"] = reasoning_effort
    fresh_kwargs.update({key: value for key, value in mode_coder_config.items() if key != "model"})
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


_HANDOFF = "Another coder stopped before it was done; unfinished changes may be present."


def _failure_chain(error):
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        yield error
        error = error.__cause__ or error.__context__


def _provider_failure(error):
    """Classify the provider's original exception, not an adapter's wrapper."""
    from snodo.infrastructure.provider_errors import provider_cannot_work

    chain = list(_failure_chain(error))
    for item in chain:
        if hasattr(item, "provider_failure_report"):
            return provider_cannot_work(item.provider_failure_report)
    return any(provider_cannot_work(item) for item in chain)



def _model_pinned(builder, mode):
    mode_obj = builder.protocol.get_mode(mode)
    config = getattr(mode_obj, "coder_config", None) or {}
    source = getattr(builder, "coder_model_source", "default")
    return bool(config.get("model")) or source not in ("default", "jev")


def execute_with_takeover(builder, loop_state):
    """Run the same dispatch with each untried fallback after provider failure."""
    from snodo.coders.base import (
        AdapterError, CoderTimeoutError, CoderUnavailableError, LLMCallError,
        ParseError, SnodoMutationError, TurnBudgetExhausted,
    )
    from snodo.infrastructure.config import load_llm_config

    fallback = list(load_llm_config().coder.fallback or [])
    pinned = _model_pinned(builder, loop_state.current_mode) if fallback else False
    tried = [getattr(builder.coder, "model", "") or "unknown"]
    summary = builder._coder_memory_summary(loop_state)
    while True:
        try:
            builder.coder._provider_takeover_enabled = bool(fallback and not pinned)
            result = builder.executor_fn(
                loop_state.task, loop_state.validation_token, builder.coder,
                builder.workspace_mcp, builder.git_mcp,
                memory_summary=summary, project_context=builder._project_context_cache,
            )
            from snodo.infrastructure.coder_rest import clear_rest
            clear_rest(getattr(builder.coder, "model", ""))
            return result
        except (CoderTimeoutError, CoderUnavailableError, TurnBudgetExhausted,
                ParseError, SnodoMutationError):
            raise
        except AdapterError as error:
            if not fallback or pinned or not _provider_failure(error):
                raise
            next_model = next((model for model in fallback if model not in tried), None)
            if next_model is None:
                raise LLMCallError(f"{error} (coders tried: {', '.join(tried)})") from error
            old_model = tried[-1]
            from snodo.infrastructure.coder_rest import rest_after_failure
            report = next((item.provider_failure_report for item in _failure_chain(error)
                           if hasattr(item, "provider_failure_report")), error)
            rest_after_failure(old_model, report)
            judging_model = builder._default_model
            judging_completion = builder._validator_runner._completion_fn
            respawn_coder(builder, next_model)
            builder._default_model = judging_model
            builder._validator_runner._completion_fn = judging_completion
            builder.coder.progress_callback = builder._progress
            tried.append(next_model)
            summary = "\n\n".join(part for part in (builder._coder_memory_summary(loop_state), _HANDOFF) if part)
            builder._progress(f"  Coder {old_model} could not work (provider unavailable or allowance exhausted); {next_model} takes over.")
            builder._progress(f"coder model: {next_model} (source: fallback)")
