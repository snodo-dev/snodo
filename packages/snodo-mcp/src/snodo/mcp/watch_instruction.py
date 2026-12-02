"""Shared guidance for following a started background job in a terminal."""


def watch_command_instruction(job_id: str) -> str:
    """Return the copy-ready terminal instruction for a specific job."""
    return (
        "From the project folder, share this command with the person to follow the run:\n\n"
        f"```sh\nsnodo logs {job_id} --watch\n```"
    )
