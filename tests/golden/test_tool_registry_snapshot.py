"""Snapshot tests for MCP tool registry and mode-to-tool mappings.

Catches accidental tool additions, removals, or mode/tool assignment changes.
"""


from snodo.mcp.tools import MODE_TOOL_MAP, TOOL_REGISTRY

EXPECTED_TOOL_KEYS = frozenset({
    "read_file",
    "write_file",
    "list_files",
    "delete_file",
    "run_tests",
    "read_diff",
    "get_status",
    "stage_files",
    "commit",
    "create_branch",
    "merge_branch",
    "delete_branch",
    "create_pr",
    "read_pr_diff",
    "post_review_comment",
    "approve_pr",
    "reject_pr",
    "merge_pr",
    "create_change_request",
    "read_change_request_diff",
    "post_change_request_comment",
    "approve_change_request",
    "request_change_request_changes",
    "merge_change_request",
    "read_change_request_discussion",
    "decompose",
    "generate_spec",
    "validate_plan",
    "propose_plan",
    "get_plan",
    "record_intent",
    "get_intent",
    "list_intents",
    "orchestrator_register",
    "orchestrator_list",
    "message_send",
    "message_read",
    "ask_operator",
    "end_operator_request",
    "run_plan",
    "queue_list",
    "queue_create",
    "queue_move",
    "queue_remove",
    "queue_validate",
    "queue_run",
    "record_task_status",
    "dispatch_task",
    "get_job_status",
    "list_jobs",
    "get_job_logs",
    "watch_job",
    "list_models",
    "resolve_model",
    "propose_adjudicate",
    "propose_set_model",
    "propose_protocol_edit",
    "validate_task",
    "recon",
    "get_recon_status",
    "get_recon_results",
    "retry_job",
    "survey",
    "intake",
    "ready",
    "protocol_schema",
    "integration_list",
    "integration_run",
})

EXPECTED_MODE_TOOL_MAP_KEYS = frozenset({
    "edit",
    "decide",
    "dispatch",
    "test",
    "validate",
    "review",
    "write",
    "approve",
    "commit",
    "merge",
    "pr",
    "plan",
    "queue",
    "read",
})


class TestToolRegistrySnapshot:
    """TOOL_REGISTRY keys must match the golden set."""

    def test_registry_keys_match_golden(self):
        actual_keys = frozenset(TOOL_REGISTRY.keys())
        assert actual_keys == EXPECTED_TOOL_KEYS, (
            f"TOOL_REGISTRY keys changed.\n"
            f"  Added:   {actual_keys - EXPECTED_TOOL_KEYS}\n"
            f"  Removed: {EXPECTED_TOOL_KEYS - actual_keys}"
        )

    def test_all_registry_entries_have_required_fields(self):
        required = {"description", "inputSchema", "mcp", "method"}
        for name, entry in TOOL_REGISTRY.items():
            missing = required - set(entry.keys())
            assert not missing, f"Tool '{name}' missing fields: {missing}"

    def test_no_registered_tool_applies_protocol_edits(self):
        """Applying a protocol edit is operator-only; no MCP tool may do it."""
        assert not [name for name in TOOL_REGISTRY if "apply" in name]

    def test_no_tool_carries_a_token_requirement(self):
        """A tool is governed by the protocol, not by a token the caller
        holds (ADR 047): the requires_token flag is gone from every schema."""
        for name, entry in TOOL_REGISTRY.items():
            assert "requires_token" not in entry, (
                f"Tool '{name}' still carries requires_token"
            )


class TestModeToolMapSnapshot:
    """MODE_TOOL_MAP structure must match the golden set."""

    def test_mode_keys_match_golden(self):
        actual_keys = frozenset(MODE_TOOL_MAP.keys())
        assert actual_keys == EXPECTED_MODE_TOOL_MAP_KEYS, (
            f"MODE_TOOL_MAP keys changed.\n"
            f"  Added:   {actual_keys - EXPECTED_MODE_TOOL_MAP_KEYS}\n"
            f"  Removed: {EXPECTED_MODE_TOOL_MAP_KEYS - actual_keys}"
        )

    def test_all_mapped_tools_exist_in_registry(self):
        for mode, tools in MODE_TOOL_MAP.items():
            for tool in tools:
                assert tool in TOOL_REGISTRY, (
                    f"Mode '{mode}' maps to tool '{tool}' which is not in TOOL_REGISTRY"
                )
