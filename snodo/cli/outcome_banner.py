"""Build the final outcome banner shown by foreground task runs."""


def build_outcome_banner(outcome: str, task_id: str, attempts: int) -> list[str]:
    """Return a three-line, box-drawn summary of a task run."""
    outcome_text = str(outcome).upper()
    attempt_text = f"{attempts} attempt" if attempts == 1 else f"{attempts} attempts"
    detail = f"Task {task_id} · {attempt_text}"
    content_width = max(len(f"FINAL OUTCOME: {outcome_text}"), len(detail))
    border = "─" * (content_width + 2)
    return [
        f"╭{border}╮",
        f"│ {f'FINAL OUTCOME: {outcome_text}':<{content_width}} │",
        f"│ {detail:<{content_width}} │",
        f"╰{border}╯",
    ]
