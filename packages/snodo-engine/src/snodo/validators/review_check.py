"""Review a finished ticket for missing work and first-round faults."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional, Set

from snodo.compiler.models import Validator
from snodo.core.interfaces import Task, ValidatorResult
from snodo.validators.change import ensure_change_context
from snodo.validators.context import ValidatorContext
from snodo.validators.llm_validator import LLMValidator
from snodo.validators.promised_files import missing_promised_files
from snodo.validators.registry import _default_registry
from snodo.validators.review_question import build_review_question
from snodo.validators.ticket_rounds import (
    _is_repair_round,
    _repair_round_view,
    ticket_text,
)


def _json_answer(text: Any) -> Optional[dict]:
    """Read the review question's JSON answer, including a fenced answer."""
    if not isinstance(text, str) or not text.strip():
        return None
    candidates = [text.strip()]
    stripped = text.strip()
    if stripped.startswith("```") and stripped.endswith("```"):
        lines = stripped.splitlines()
        candidates.append("\n".join(lines[1:-1]).strip())
    for candidate in candidates:
        try:
            value = json.loads(candidate)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if not isinstance(value, dict) or not isinstance(value.get("missing"), list):
            continue
        if "findings" in value and not isinstance(value["findings"], list):
            continue
        return value
    # Also accept JSON surrounded by a short prose answer, as the legacy
    # single-completion parser does.  A severity-only verdict is not an answer.
    try:
        from snodo.validators.llm_response_parsing import try_extract_json

        value = try_extract_json(text, "review")
    except Exception:  # noqa: BLE001 — an unusable answer uses the base fallback
        return None
    if not isinstance(value, dict) or not isinstance(value.get("missing"), list):
        return None
    if "findings" in value and not isinstance(value["findings"], list):
        return None
    return value


def _missing_text(item: Any) -> str:
    if isinstance(item, dict):
        part = str(item.get("part") or item.get("missing") or "Missing part")
        where = str(item.get("where") or "").strip()
        return f"- {part}" + (f" ({where})" if where else "")
    return f"- {item}"


def _finding_text(item: Any) -> str:
    if not isinstance(item, dict):
        return f"- {item}"
    location = str(item.get("file") or "changed file")
    line = item.get("line")
    if line is not None:
        location += f":{line}"
    wrong = str(item.get("wrong") or "").strip()
    effect = str(item.get("effect") or "").strip()
    detail = " ".join(part for part in (wrong, effect) if part)
    return f"- {location}: {detail}" if detail else f"- {location}"


class ReviewValidator(LLMValidator):
    """Judge the root ticket after code and independent test results."""

    cache_subject = "ticket+tree+round"
    waits_for_tests = True
    skip_on_failed_tests = True

    def __init__(
        self,
        validator_spec: Validator,
        completion_fn=None,
        model: str = "",
    ):
        super().__init__(validator_spec, completion_fn, model)
        self._review_question = ""
        self._first_round = True
        self._include_findings = False
        self._missing_promised: list[str] = []

    @classmethod
    def registered_type(cls) -> str:
        return "review"

    def _prepare(self, context: ValidatorContext) -> None:
        self._first_round = not _is_repair_round(context)
        ticket = ticket_text(context)
        workspace = context.workspace_mcp
        root = (
            workspace
            if isinstance(workspace, (str, Path))
            else getattr(workspace, "project_root", None)
        )
        if not isinstance(root, (str, Path)):
            root = getattr(context, "working_directory", "")
        try:
            self._missing_promised = (
                missing_promised_files(ticket, root)
                if isinstance(root, (str, Path)) and root
                else []
            )
        except Exception:  # noqa: BLE001 — an unavailable path read is not a verdict
            self._missing_promised = []

        artifacts = list(getattr(context, "artifacts", None) or [])
        if self._first_round:
            change = ensure_change_context(context)
        else:
            _, _, change = _repair_round_view(context, artifacts)
        self._include_findings = bool(
            self._first_round
            and change is not None
            and str(getattr(change, "diff", "") or "").strip()
        )
        self._review_question = build_review_question(
            ticket=ticket,
            change=change,
            test_results=list(getattr(context, "execution_evidence", None) or []),
            missing_promised_files=self._missing_promised,
            first_round=self._first_round,
        )

    def _question(self, context: ValidatorContext) -> str:
        self._prepare(context)
        return self._review_question

    def _build_tool_loop_prompt(
        self,
        context: ValidatorContext,
        active_names: Set[str],
        total_turns: int = 20,
    ) -> str:
        """Use the fixed question and adapt its JSON answer to the tool loop."""
        return self._question(context) + (
            "\n## Available Tools\n"
            "You may call the declared read-only tools to inspect the work.\n"
            "To deliver the JSON answer above, call "
            "`submit_verdict(task_id, severity, justification)` with severity "
            "'pass' and put that JSON object, unchanged, in justification. "
            "The review check interprets the answer; do not substitute a "
            "severity judgement of your own.\n"
        )

    def _build_prompt(self, context_or_task: Any) -> str:
        context = context_or_task
        if isinstance(context, Task):
            context = ValidatorContext(task=context, phase="post_execute")
        return self._question(context)

    def _result_from_answer(
        self, answer: dict, original: Optional[ValidatorResult] = None
    ) -> ValidatorResult:
        missing = list(answer.get("missing") or [])
        findings = list(answer.get("findings") or []) if self._include_findings else []
        missing_lines = [_missing_text(item) for item in missing]
        missing_lines.extend(
            f"- Promised file is missing: {path}" for path in self._missing_promised
        )
        finding_lines = [_finding_text(item) for item in findings]
        justification = (
            "## Missing from the ticket\n"
            + ("\n".join(missing_lines) if missing_lines else "- None.")
            + "\n\n## Please look at this\n"
            + ("\n".join(finding_lines) if finding_lines else "- None.")
            + "\n\nFix what is true; when one is not true, leave the code as it is "
            "and say why in one sentence in the closing report."
        )
        blocked = bool(missing_lines) or bool(finding_lines)
        severity = "blocker" if blocked else "pass"
        updates = {"severity": severity, "justification": justification}
        if original is not None:
            return original.model_copy(update=updates)
        return ValidatorResult(
            validator_id=self.validator_spec.validator_id,
            model=self.model or None,
            **updates,
        )

    def _extract_submit_verdict(
        self, tool_calls: list, *, expected_task_id: str
    ) -> Optional[ValidatorResult]:
        """Accept a direct review JSON submission as well as a verdict wrapper."""
        for call in tool_calls or []:
            if call.function.name != "submit_verdict":
                continue
            try:
                args = json.loads(call.function.arguments)
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if not isinstance(args, dict) or not isinstance(args.get("missing"), list):
                continue
            from snodo.validators import verdict_subject

            rejection = verdict_subject.reject_wrong_subject(
                args, expected_task_id, self.validator_spec.validator_id
            )
            if rejection is not None:
                return rejection
            findings = args.get("findings", [])
            if not isinstance(findings, list):
                continue
            answer = {"missing": args["missing"], "findings": findings}
            return ValidatorResult(
                validator_id=self.validator_spec.validator_id,
                severity="pass",
                justification=json.dumps(answer),
            )
        return super()._extract_submit_verdict(
            tool_calls, expected_task_id=expected_task_id
        )

    def _parse_response(self, response_text: str) -> ValidatorResult:
        answer = _json_answer(response_text)
        if answer is not None:
            return self._result_from_answer(answer)
        return super()._parse_response(response_text)

    @staticmethod
    def _answer_completion(completion_fn: Any, task_id: str) -> Any:
        """Let a JSON prose answer pass through the shared submit-verdict loop."""

        def completion(**kwargs: Any) -> Any:
            response = completion_fn(**kwargs)
            try:
                choice = response.choices[0]
                message = choice.message
                if getattr(message, "tool_calls", None):
                    return response
                content = getattr(message, "content", None)
                if _json_answer(content) is None:
                    return response
                call = SimpleNamespace(
                    id="review_json_answer",
                    function=SimpleNamespace(
                        name="submit_verdict",
                        arguments=json.dumps(
                            {
                                "task_id": task_id,
                                "severity": "pass",
                                "justification": content,
                            }
                        ),
                    ),
                )
                message.tool_calls = [call]
                choice.finish_reason = "tool_calls"
            except Exception:  # noqa: BLE001 — leave the response to the base parser
                return response
            return response

        return completion

    def evaluate(self, context_or_task: Any) -> ValidatorResult:
        if isinstance(context_or_task, Task):
            context = ValidatorContext(
                task=context_or_task,
                completion_fn=self._completion_fn,
                model=self.model,
                phase="post_execute",
            )
        else:
            context = context_or_task
        failed_test = next(
            (
                item
                for item in (getattr(context, "execution_evidence", None) or [])
                if getattr(item, "error", False)
                or getattr(item, "severity", None) in ("warn", "blocker")
            ),
            None,
        )
        if failed_test is not None:
            return ValidatorResult(
                validator_id=self.validator_spec.validator_id,
                severity="blocker",
                justification=(
                    "Review check not started: test command failed "
                    f"({failed_test.validator_id}: {failed_test.justification})"
                ),
            )
        # Keep the authoritative ticket in every downstream tool-loop input,
        # including plugin tools, without mutating the runner's task object.
        context = copy.copy(context)
        if isinstance(context.task, Task):
            context.task = context.task.model_copy(
                update={"spec": ticket_text(context)}
            )
        completion_fn = context.completion_fn or self._completion_fn
        if completion_fn is not None and getattr(self.validator_spec, "tools", None):
            context.completion_fn = self._answer_completion(
                completion_fn, context.task.id
            )
            self._completion_fn = context.completion_fn
            self._alternatives = [
                self._answer_completion(alternative, context.task.id)
                for alternative in self._alternatives
            ]
        result = super().evaluate(context)
        if isinstance(result, ValidatorResult) and not result.error:
            answer = _json_answer(result.justification)
            if answer is not None:
                return self._result_from_answer(answer, result)
        return result


_default_registry.register(ReviewValidator.registered_type(), ReviewValidator)
