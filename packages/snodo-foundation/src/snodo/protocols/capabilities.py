"""Protocol capability names and their MCP tool expansions."""

# Cross-layer contract for protocol edit proposals stored in
# session.checkpoint.decisions["pending_decisions"]. The MCP layer writes
# them and the CLI reads them without importing one another.
PROTOCOL_PROPOSAL_KEY = "protocol"
PROTOCOL_EDIT_TYPE = "protocol_edit"
PROTOCOL_APPLY_COMMAND = "snodo protocol apply"
PROTOCOL_APPLY_INSTRUCTION = f"Run: {PROTOCOL_APPLY_COMMAND}"

MODE_TOOL_MAP = {
    "edit": ["integration_list", "read_file", "list_files", "list_models", "resolve_model", "recon", "get_recon_status", "get_recon_results"],
    "write": ["write_file"],
    "decide": ["propose_adjudicate", "propose_set_model", "propose_protocol_edit"],
    "dispatch": ["dispatch_task", "get_job_status", "list_jobs", "get_job_logs", "watch_job", "retry_job"],
    "test": ["run_tests"],
    "validate": ["run_tests"],
    "review": ["integration_list", "read_file", "list_files", "read_diff", "get_status", "recon", "get_recon_status", "get_recon_results"],
    "approve": ["stage_files", "commit"],
    "commit": ["stage_files", "commit"],
    "merge": ["create_branch", "stage_files", "commit", "merge_branch", "delete_branch"],
    "pr": [
        "create_change_request", "read_change_request_diff",
        "post_change_request_comment", "approve_change_request",
        "request_change_request_changes", "merge_change_request",
        "read_change_request_discussion", "create_pr", "read_pr_diff",
        "post_review_comment", "approve_pr", "reject_pr", "merge_pr",
    ],
    "plan": [
        "integration_run",
        "decompose", "generate_spec", "validate_plan",
        "propose_plan", "get_plan", "run_plan", "record_task_status",
        "record_intent", "get_intent", "list_intents",
        "orchestrator_register", "orchestrator_list", "message_send", "message_read",
        "ask_operator", "end_operator_request",
        "queue_list", "queue_create", "queue_move", "queue_remove", "queue_validate", "queue_run",
    ],
    "queue": ["integration_run", "queue_list", "queue_create", "queue_move", "queue_remove", "queue_validate", "queue_run"],
    "read": ["integration_list", "read_file", "list_files"],
}
