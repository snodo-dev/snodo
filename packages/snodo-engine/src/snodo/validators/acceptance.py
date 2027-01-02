"""Acceptance validator — judges produced artifacts against the task's
acceptance criteria.

FILE: snodo/validators/acceptance.py (Fixes #54)

The pipeline verifies that the repository still works (quality runs the test
suite) but nothing verifies that the task was carried out.  A coder that does
part of the job — no test for the new feature, no ADR recording a decision the
code now contradicts — passes every validator and auto-merges.

This validator runs post-execute and judges the produced artifacts against the
acceptance criteria in the task spec.  It is a completeness check against the
spec, not a correctness check of the code (that is ``quality``'s job).

Design (ADR 028):

- **Warn, not blocker.** "You forgot the test" is exactly the kind of fault a
  coder can fix given the feedback, so a miss routes to recovery (warn) rather
  than a hard halt.  The validator is shipped with ``severity_cap: warn`` so a
  miss can never hard-block even if a protocol forgets the cap.
- **Unverified is not passed.** Tree-verifiable criteria are judged from the
  artifacts. Execution criteria defer to independent execution evidence; if
  none covers a criterion, it is reported as not verified and produces a warn.
- **Not a second ``quality``.** It judges completeness against the spec, not
  correctness of the code.  It never runs commands; it reads the tree.
"""

import re
from typing import Set

from snodo.compiler.models import Validator
from snodo.validators.change import ensure_change_context, render_change_block
from snodo.validators.context import ValidatorContext
from snodo.validators.llm_validator import LLMValidator
from snodo.validators.registry import _default_registry
from snodo.validators.ticket_rounds import _is_repair_round, _repair_round_view

_MD_ACCEPTANCE_HEADER = re.compile(
    r"^(#{1,6})\s*(?:\*{0,2}|_{0,2})\s*(?:acceptance(?:\s+criteria|\s+criterion)?|done\s+when|done):?\s*(?:\*{0,2}|_{0,2}):?\s*$",
    re.IGNORECASE,
)

_LINE_ACCEPTANCE_HEADER = re.compile(
    r"^(?:\*{1,2}|_{1,2})?\s*(?:acceptance(?:\s+criteria|\s+criterion)?|done\s+when|done):?\s*(?:\*{1,2}|_{1,2})?:?\s*$",
    re.IGNORECASE,
)

_MD_HEADER = re.compile(r"^(#{1,6})\s+\S")
_BOLD_HEADER = re.compile(r"^(\*{1,2}|_{1,2})[^*_]{1,60}\1:?$")
_UPPERCASE_HEADER = re.compile(r"^[A-Z0-9][A-Z0-9 _/\-–—]{0,60}:?$")
_COLON_HEADER = re.compile(r"^[A-Z][A-Za-z0-9 _/\-–—]{0,40}:?$")
_LIST_OR_CODE_ITEM = re.compile(r"^(?:[-*+]|\d+[\.)]|\[[ xX]\]|\([0-9a-zA-Z]+\))\s+|^(?:```|~~~)")


def _is_heading(line: str, opener_md_level: int | None = None) -> bool:
    """Check if a line is a standalone heading that terminates the section."""
    raw = line.rstrip("\r\n")
    stripped = raw.strip()
    if not stripped:
        return False
    if raw.startswith((" ", "\t")):
        return False
    if _LIST_OR_CODE_ITEM.match(stripped):
        return False
    if stripped.endswith((".", ",", ";", "?", "!")):
        return False
    if len(stripped) > 80:
        return False

    md = _MD_HEADER.match(stripped)
    if md:
        level = len(md.group(1))
        if opener_md_level is not None:
            return level <= opener_md_level
        return True

    if _BOLD_HEADER.match(stripped):
        return True

    if _UPPERCASE_HEADER.match(stripped) and re.search(r"[A-Z]", stripped):
        return True

    if _COLON_HEADER.match(stripped):
        return True

    return False


def extract_acceptance_section(spec: str) -> str:
    """Extract delimited acceptance section from a task spec.

    When a spec delimits its acceptance section (via markdown header, bare
    heading, or colon-delimited line like 'Acceptance criteria:' or 'DONE WHEN'),
    returns only that section so the acceptance judge evaluates its remit rather
    than exploring the entire spec (Fixes #224, Fixes #225). When no delimited
    section is found, returns the full spec unchanged as an honest fallback.
    """
    if not spec:
        return ""

    lines = spec.splitlines(keepends=True)
    start_idx = None
    opener_md_level = None

    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        md_match = _MD_ACCEPTANCE_HEADER.match(stripped)
        if md_match:
            start_idx = i
            opener_md_level = len(md_match.group(1))
            break
        if _LINE_ACCEPTANCE_HEADER.match(stripped):
            start_idx = i
            break

    if start_idx is None:
        return spec

    end_idx = len(lines)
    for i in range(start_idx + 1, len(lines)):
        line = lines[i]
        if _is_heading(line, opener_md_level=opener_md_level):
            end_idx = i
            break

    section = "".join(lines[start_idx:end_idx]).strip()
    return section if section else spec


class AcceptanceValidator(LLMValidator):
    """Post-execute validator that judges artifacts against acceptance criteria.

    Reuses the LLMValidator tool loop unchanged; only the judge prompt differs.
    """

    #: The runner decides the cache subject structurally. A post-execute judge
    #: that reads the spec is keyed on spec plus tree: an unchanged spec and
    #: tree reuse the verdict, while a changed spec or tree is judged again.
    cache_subject = "tree"
    waits_for_tests = True
    cache_reads_spec = True

    def __init__(
        self,
        validator_spec: Validator,
        completion_fn=None,
        model: str = "",
    ):
        super().__init__(validator_spec, completion_fn, model)

    @classmethod
    def registered_type(cls) -> str:
        return "acceptance"

    def _build_tool_loop_prompt(
        self,
        context: ValidatorContext,
        active_names: Set[str],
        total_turns: int = 20,
    ) -> str:
        """Judge the produced artifacts against the task's acceptance criteria.

        The task spec is the source of the acceptance criteria. When a spec
        delimits its acceptance section, only that section is passed; otherwise
        the full spec is passed as fallback. The judge is told to distinguish
        "unmet" (verifiable from the tree and demonstrably absent) from
        "uncheckable" (device behaviour or human judgement) from unmet criteria.
        Execution criteria are adjudicated from independent execution evidence.

        The produced change rides in on the context, keyed on phase
        (Fixes #267): without it a judge spends every turn rediscovering which
        files the coder had touched.
        """
        artifacts = list(getattr(context, "artifacts", None) or [])
        change = ensure_change_context(context)
        repair_note = ""
        if _is_repair_round(context):
            artifacts, round_files, change = _repair_round_view(context, artifacts)
            round_file_text = "\n".join(
                f"  - {path}" for path in round_files
            ) or "  (none)"
            repair_note = (
                "\n## Repair Round\n"
                "This is a repair round: earlier rounds of this ticket already "
                "did part of the work. The Produced Artifacts list and Code "
                "Change below cover the WHOLE ticket from the start of its work "
                "to now, not only this round.\n"
                "Files changed in this round:\n"
                f"{round_file_text}\n"
                "Judge each acceptance criterion against the current tree as a "
                "whole: a criterion is MET when the tree meets it, whichever "
                "round did the work. Do not report a criterion as UNMET merely "
                "because this round did not touch the files or work that "
                "satisfy it; only a criterion the current tree does not meet is "
                "a finding.\n"
            )
        artifact_text = "\n".join(f"  - {a}" for a in artifacts) or "  (none)"
        task_spec = (
            extract_acceptance_section(context.task.spec)
            if context.task and context.task.spec
            else ""
        )
        execution_evidence = list(getattr(context, "execution_evidence", None) or [])
        evidence_text = "\n".join(
            f"- {r.validator_id}: {r.severity}; {r.justification}"
            for r in execution_evidence
        ) or "(none)"

        prompt_parts = [
            "You are an acceptance validator for a software development protocol.\n",
            "The task below was carried out and produced artifacts.  Judge the "
            "produced artifacts against the task's ACCEPTANCE CRITERIA.\n",
            "\n",
            "## Phase\n",
            "You are inspecting COMPLETED work. The described change has been "
            "implemented; judge the finished result. Absence of the described "
            "work, or of the tests and tooling it requires, IS a finding.\n",
            "\n",
            "## Task\n",
            f"{task_spec}\n",
            "\n",
            "## Produced Artifacts\n",
            f"{artifact_text}\n",
        ]
        if repair_note:
            prompt_parts.append(repair_note)
        prompt_parts.extend([
            "\n## Independent Execution Evidence\n",
            "Only independent validator results are evidence; coder claims are not.\n",
            f"{evidence_text}\n",
            # The diff, when a git range exists.  The artifact-list fallback
            # is not rendered here: the Produced Artifacts section above is
            # this prompt's list already (Fixes #267).
            render_change_block(change),
        ])

        mutations = []
        if hasattr(context, "code_artifact") and getattr(context.code_artifact, "metadata", None):
            mutations = context.code_artifact.metadata.get("test_governing_mutations", [])
        elif hasattr(context, "metadata") and isinstance(context.metadata, dict):
            mutations = context.metadata.get("test_governing_mutations", [])

        if mutations:
            mutation_lines = [f"  - {m['path']} ({m['kind']})" for m in mutations if isinstance(m, dict)]
            prompt_parts.extend([
                "\n",
                "## Test-Governing File Modifications Detected (ADR 040)\n",
                "The coder modified or deleted test-governing files during this task:\n",
                "\n".join(mutation_lines),
                "\n\n",
                "ATTENTION: Evaluate whether these test-governing file changes were explicitly authorized by "
                "the task specification or if they represent unauthorized test weakening or deletion. If a test file "
                "was modified or deleted to suppress failures without spec authorization, report this as UNMET with severity='warn'.\n",
            ])

        prompt_parts.extend([
            "\n",
            "## Available Tools\n",
            "You may call read-only tools to inspect files and git history.\n",
            "When you are ready to deliver your verdict, call the\n",
            "`submit_verdict(task_id, severity, justification)` tool — this is the\n",
            "ONLY way to return your verdict.  Do NOT narrate your verdict\n",
            "as prose; use the tool.\n",
            "\n",
            "## Tool Budget\n",
            f"You have {total_turns} interaction turn(s) to inspect the repository and deliver a verdict.\n",
            "As you approach this limit, return a verdict based on the evidence you have gathered.\n",
            "An incomplete verdict from a judge who acted responsibly is preferable to running out of turns.\n",
            "\n",
            "## Instructions\n",
            "Identify the acceptance criteria in the task spec (look for "
            "explicit 'acceptance criteria', 'done when', 'must', or a "
            "numbered list of requirements).  For EACH criterion, decide:\n",
            "- MET: the produced artifacts satisfy it. Evidence exists in the tree.\n",
            "- UNMET: the criterion is verifiable from the tree and the produced "
            "artifacts demonstrably do not satisfy it. This is a finding.\n",
            "- UNCHECKABLE: device behaviour, human judgement, or performance under load. "
            "Do not count these as MET or imply they passed; these alone are NEVER a finding.\n",
            "- EXECUTION: tests, make gate, builds, and other command requirements rely "
            "only on Independent Execution Evidence above. Cite the validator, verdict, "
            "and justification relied on. A passing quality gate includes its command, "
            "exit code and bounded output excerpt; that result is execution evidence for "
            "command-based criteria, even if you cannot rerun the gate yourself. Do not "
            "call a gate-only criterion unmet when the gate passed. Failing evidence means "
            "unmet. If no evidence covers it, plainly say it was not verified and treat it "
            "as unmet. Never infer success from the "
            "tree or coder claims.\n",
            "\n",
            "A tree-verifiable unmet criterion or execution criterion without passing "
            "evidence is a WARN, never a blocker. Only criteria met in the tree or "
            "covered by passing independent evidence count as met. If all criteria are "
            "met, return pass. If the task spec has no acceptance criteria, return pass "
            "and say so.\n",
            "\n",
            "Use tools to read files if needed.  Then call submit_verdict with "
            "severity in [\"pass\", \"warn\", \"blocker\"] and a concise "
            "justification naming each unmet criterion and the evidence.\n",
        ])

        if getattr(self.validator_spec, "check_tool_access", False):
            prompt_parts.extend([
                "\n",
                "## Tool Access Safety\n",
                "This validator has check_tool_access enabled. If an acceptance "
                "criterion requires runtime or other verification that none of "
                f"your declared tools ({', '.join(getattr(self.validator_spec, 'tools', []) or []) or '(none)'}) "
                "can perform and no independent execution evidence covers it, do not pass it. Submit a "
                "blocker and include tool_access_missing with the exact criterion "
                "and missing capability. The orchestrator must run recon and fold "
                "its findings into a smaller or more detailed spec.\n",
            ])

        return "".join(prompt_parts)


_default_registry.register(AcceptanceValidator.registered_type(), AcceptanceValidator)
