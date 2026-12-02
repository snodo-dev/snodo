from snodo.mcp.watch_instruction import watch_command_instruction


def test_watch_instruction_interpolates_only_job_id():
    assert watch_command_instruction("j_123") == (
        "From the project folder, share this command with the person to follow the run:\n\n"
        "```sh\nsnodo logs j_123 --watch\n```"
    )
