# Architecture Decision Records

Snodo design decisions extracted from the development audit log and `.snodo/bootstrap/decisions.md`. Each ADR follows the Nygard format: **Title**, **Status**, **Context**, **Decision**, **Consequences**, **Alternatives**. One page or less each.

A record in force has a `## Rules` section with one to three short rules for agents; the record remains the authority.

| ADR | Title | Date | Audit-log anchor |
|-----|-------|------|-----------------|
| [001](001-pyjwt-over-custom-hmac.md) | PyJWT over custom HMAC signing | 2025-05-27 | Task 7.7 (`tokens.py`) |
| [002](002-warn-withholds-approval.md) | Warn withholds approval in policy thresholds | 2025-06-01 | Policy semantic fix (`policy.py`) |
| [003](003-escalate-halt-resolve-resume.md) | ESCALATE as halt → resolve → resume | 2025-05-27 | Task 7.10 (`loop.py`) |
| [004](004-constraint-predicate-framework.md) | Constraint predicate framework | 2025-05-27 | Task 7.8 (`predicates/`) |
| [005](005-protocol-adherence-validator.md) | Protocol-adherence validator from mode profiles | 2025-05-27 | Task 7.11 |
| [006](006-severity-cap.md) | Severity cap for validators under evaluation | 2025-05-31 | Task 7.17 (`models.py`) |
| [007](007-coder-adapter-provider-pattern.md) | Coder adapter + code-host provider pattern | 2025-05-25 | Tasks 4.10, 4.6 |
| [008](008-file-backed-session-checkpoint.md) | File-backed session checkpoint over in-memory state | 2025-05-27 | Task 7.3 (`session.py`) |
| [009](009-fastmcp-over-custom-transport.md) | FastMCP over custom MCP transport | 2025-05-25 | Task 4.5 (`transport.py`) |
| [010](010-gitpython-over-subprocess.md) | GitPython over subprocess for git operations | 2025-05-25 | Task 4.7 (`git.py`) |
| [011](011-typer-over-argparse.md) | Typer over argparse for CLI | 2025-05-25 | Task 4.8 (`main.py`) |
| [012](012-project-identity-from-git-remote.md) | Project identity is the git remote, or nothing | 2026-09-02 | Identity resolution (`project.py`) |
| [013](013-kleene-closure-auto-fix-recovery.md) | Kleene-closure auto-fix recovery loop | 2026-06-28 | Recovery driver (`closure.py`) |
| [014](014-trusted-repository-threat-model.md) | Trusted-repository threat model and `init` consent gate | 2026-08-21 | Threat-model decision (`init_cmd.py`) |
| [015](015-mcp-validation-four-outcome-contract.md) | Real validation on the MCP path + the outcome contract (five outcomes) | 2026-08-21 | `handle_validate_task` (`server.py`) |
| [016](016-token-single-use-sqlite-store.md) | Shared SQLite store for validation-token single-use | 2026-08-22 | `TokenStore` (`tokens.py`) |
| [017](017-wf1-exclusive-tools.md) | WF1 relaxed to exclusivity on approval-conferring tools | 2026-08-23 | Superseded by 047 (load-time rule stands) |
| [018](018-auto-merge-task-branches.md) | Auto-merge task branches on successful completion | 2026-08-24 | `_merge_on_success` (`run_cmd.py`) |
| [019](019-phase-aware-validator-prompts.md) | Phase-aware validator prompts + read tools for repository-content validators | 2026-08-24 | `_phase_frame` (`llm_validator.py`) |
| [020](020-wave-classifier-config.md) | Wave classification reads `ClassifierConfig`; classifier model resolved once | 2026-08-24 | `_migrate_wave_classifier_keys` (`config.py`) |
| [021](021-recovery-builds-from-original-task.md) | Recovery builds from the original task, not the previous attempt | 2026-08-24 | `_spawn_recovery_subtask` (`loop.py`) |
| [022](022-machine-interface.md) | A versioned machine interface (`--json`) for integrations | 2026-08-24 | `json_output.py` + `validate_cmd.py` |
| [023](023-spec-authoring-spec-quality-critique.md) | Spec-authoring receives only spec-quality critique | 2026-08-24 | `judges_spec` (`models.py`) + `_spec_authoring_reentry` |
| [024](024-environment-preparation-and-task-isolation.md) | Environment preparation before task execution | 2026-08-24 | `environment.py` + `governance.py` |
| [025](025-unborn-head-worktree-fails-loud.md) | Unborn-HEAD worktree creation fails loud, never degrades to no isolation | 2026-08-24 | `create_worktree` + `setup_for_task` (`worktree.py`) |
| [026](026-protocol-protected-from-agent-mutation.md) | Protocol and governance state protected from agent tool-surface mutation | 2026-08-24 | `workspace.py` + `git.py` + `coders/` |
| [027](027-in-place-coder-snodo-mutation-halt.md) | In-place coder .snodo/ mutations are detected and halt as a blocker | 2026-08-25 | `coders/base.py` + `engine/loop.py` |
| [028](028-acceptance-validator.md) | Post-execute acceptance validator judges artifacts against the task's acceptance criteria | 2026-08-25 | `validators/acceptance.py` + `validators/runner.py` |
| [029](029-per-mode-recovery-depth.md) | Per-mode max_recovery_depth override | 2026-08-25 | `resolve_mode_setting` (`models.py`) |
| [030](030-in-place-coder-owns-commit.md) | In-place coder adapters own the commit, so the review channel is the artifact channel | 2026-08-26 | `coders/base.py` + `coders/opencode_adapter.py` |
| [031](031-first-class-verification-audit-events.md) | First-class verification events in audit trail and blocking unverified merges | 2026-08-26 | `quality.py` + `run_cmd.py` |
| [032](032-patch-coverage-enforcement.md) | Patch coverage measurement over modified lines | 2026-08-26 | `patch_coverage.py` + `ci.yml` |
| [033](033-tool-loop-repeat-read-deduplication.md) | Tool loop repeat read memory and result preservation | 2026-08-26 | `litellm.py` + `llm_validator.py` |
| [034](034-opencode-path-experimental.md) | The opencode coder path is experimental, not supported | 2026-08-26 | `init_cmd.py` + `docs/protocol.md` |
| [035](035-declared-coder-capability-interface.md) | Declared coder-adapter capability interface; "coder produced nothing" is always a fault | 2026-08-26 | `core/interfaces.py` + `engine/nodes/executor.py` |
| [036](036-operator-human-review-tracking.md) | Operator human review tracking via audit log events | 2026-08-26 | `task_cmd.py` + `audit.py` |
| [037](037-changelog-union-merge.md) | CHANGELOG.md merges with `merge=union`, not fragment files | 2026-08-27 | `.gitattributes` + `test_changelog_union_merge.py` |
| [038](038-orchestrator-role-and-audit-contract.md) | The Orchestrator Role & Audit Trail Contract | 2026-08-27 | `docs/decisions/038-orchestrator-role-and-audit-contract.md` |
| [039](039-validation-independent-of-coder.md) | Validation is independent of the coder; engine builds its LLM client from configuration | 2026-08-30 | `engine/loop.py` (`GraphBuilder.__init__`) |
| [040](040-coder-observes-declared-test-runner.md) | The coder observes the declared test runner; the validators still judge | 2026-09-01 | `coders/litellm.py` + `tools/shell.py` + `validators/acceptance.py` |
| [041](041-modules-scope-tooling-not-modes.md) | A module is a scope, not a mode | 2026-09-07 | `compiler/models.py` (`Module`) + `compiler/verifier.py` (`check_modules`) |
| [042](042-abstention-rejudges-not-recovers.md) | An abstention re-judges the judge, not the coder | 2026-09-13 | Superseded by 045 |
| [043](043-halt-payload-attempt-history.md) | A halt payload records the attempts that produced the result | 2026-09-13 | Superseded by 045 |
| [044](044-intake-proposes-criteria.md) | Intake proposes criteria from decision records; the operator accepts | 2026-09-13 | `snodo/survey/criteria.py` + `intake_cmd.py` |
| [045](045-a-judge-is-made-to-decide.md) | A judge is made to decide; a non-verdict is an error | 2026-09-14 | `validators/llm_validator.py` + `core/interfaces.py` (`ValidatorResult`) |
| [046](046-unknown-llm-config-key-fails-loud.md) | An unknown `llm` config key is rejected, not silently dropped | 2026-09-16 | `infrastructure/config.py` (`LlmConfig` + section models) |
| [047](047-mcp-tools-governed-not-token-gated.md) | An MCP tool is governed by the protocol, not by a token the caller must hold | 2026-09-16 | `mcp/server.py` + `mcp/tools.py` (supersedes 017 as the tool-surface record) |
| [048](048-coder-report-shape.md) | A coder report is best-effort evidence; it carries a shape, never a verdict | 2026-09-16 | `coders/report.py` (`CoderReport` + `parse_coder_report`) |
| [049](049-protected-paths-detect-before-prevention.md) | Declared protected paths are detected from the task branch diff | 2026-09-17 | `Protocol.protected_paths` + post-execute gate |
| [050](050-repeat-reads-are-free-but-bounded.md) | A validator's repeat-read turns are free but separately bounded | 2026-09-18 | `validators/llm_validator.py` (`_evaluate_with_tools`) |
| [051](051-coder-containment-is-declared-not-deployed.md) | Coder containment is a declared property, not a deployment detail | 2026-09-21 | `coders/opencode_container.py` + coder definition |
| [052](052-validator-tool-access-is-a-declared-opt-in.md) | A validator's fail-safe on unreachable verification is a declared, per-validator opt-in | 2026-09-22 | `ValidatorConfig` (`compiler/models.py`) + validator protocol entries |
| [053](053-plans-run-from-queues.md) | Plans run from queues; a queue stops at its first unfinished plan | 2026-09-24 | `snodo queue` |
| [054](054-cloud-sees-recons-queues-and-delivered-commits.md) | The cloud sees recons, the plan hierarchy and the commits a merge delivered | 2026-09-24 | `cloud_liveness.py` + `recon/` + `run_merge.py` (proposed) |
| [055](055-orchestrator-pubsub-by-plan.md) | Orchestrator pub/sub coordination by plan | 2026-10-03 | Proposed client-side counterpart to cloud-hosted per-organisation streams |
| [056](056-full-task-spec-by-hash.md) | Full task specs in the cloud live view by content hash | 2026-10-04 | `cloud_liveness.py` (proposed) |
| [057](057-headless-login-by-pasted-code.md) | Headless cloud login by pasting an OAuth code | 2026-10-04 | `cloud_oauth_client.py` + `cloud_cmd.py` |
| [058](058-protected-path-advisory-guidance-and-merge-base-detection.md) | Protected-path guidance is advisory; detection uses the task's merge base | 2026-10-15 | `Protocol.protected_paths` + post-execute gate |
| [059](059-verdict-names-its-task.md) | A submitted verdict names the task it judged | 2026-10-16 | Fixes #951; `validators/verdict_subject.py` + `validators/llm_validator.py` |
| [060](060-intent-record.md) | Operator intent is a first-class record | 2026-10-31 | Fixes #1042; intent audit record + plan reference |
| [061](061-chatgpt-subscription-auth.md) | ChatGPT subscription authentication through an explicit provider mode | 2026-11-01 | Fixes #1055; ChatGPT OAuth provider |
| [062](062-dashboard-writes-the-protocol-file.md) | The dashboard writes the protocol file | 2026-11-16 | Dashboard protocol editor (Fixes #1276) |
| [063](063-validator-fallback-on-operational-failure.md) | Validator fallback only on operational failure | 2026-11-16 | Validator model fallback policy (Fixes #1290) |
| [064](064-intake-proposes-decision-records-from-code.md) | Intake proposes decision records from code | 2026-11-18 | `snodo intake --generate-adr` (Fixes #1303) |
| [065](065-guard-package-contract.md) | TypeScript guard package contract | 2026-12-03 | @snodo/guard contract (Fixes #1419) |
| [066](066-operator-owned-plan-files-are-not-workspace-escapes.md) | Operator-owned plan files are not workspace escapes | 2026-12-05 | Amends ADR 058 clarification (2026-10-30); amendment 2026-12-16; Fixes #1488, #1770 |
| [067](067-optional-plugins-come-from-a-catalogue.md) | Optional plugin packages come from a catalogue | 2026-12-10 | Fixes #1639 |
| [068](068-dashboard-hosts-an-existing-agent-as-orchestrator.md) | The dashboard hosts an existing agent as orchestrator | 2026-12-18 | Accepted; Fixes #1845 |
| [069](069-dashboard-edits-the-user-config.md) | The dashboard edits the user config | 2026-12-19 | Accepted; Fixes #1846 |
| [070](070-orchestrator-chat-talks-through-the-dashboard.md) | The orchestrator chat talks through the dashboard | 2026-12-18 | Accepted; Fixes #1865 |
| [071](071-operator-questions-reach-the-dashboard-chat.md) | Operator questions reach the dashboard chat | 2026-12-19 | Accepted; Fixes #1894 |
| [072](072-telemetry-is-opt-in-opentelemetry.md) | Telemetry is opt-in OpenTelemetry | 2026-12-20 | Accepted; Fixes #1919 |
| [073](073-plan-graph-event-carries-the-intent-id.md) | The plan graph event carries the intent id | 2026-12-24 | Fixes #2220; `plan_graph` event at cloud interface 10 (amends ADR 060) |
| [074](074-plan-detail-event-and-plan-view-library.md) | The plan detail event and the shared plan view library | 2026-12-25 | Fixes #2254; `plan_detail` event at cloud interface 11 and @snodo/plan-view (amends ADR 073) |
| [075](075-liveness-join-keys-at-interface-12.md) | Liveness join keys at cloud interface 12 | 2026-12-25 | Fixes #2267; liveness join keys at cloud interface 12 (amends ADR 054 and ADR 074) |
| [076](076-intent-sources.md) | Intent sources | 2026-12-27 | Fixes #2343; `intent_sources` category and optional source block on intent records (amends ADR 060) |
| [077](077-a-shared-config-is-pulled-by-hand.md) | A shared config is pulled by hand | 2026-12-28 | Fixes #2394; `snodo config pull` replaces the user config after a backup and strict validation (builds on ADR 069 and ADR 046) |
| [078](078-signing-keys-belong-to-the-machine.md) | Signing keys belong to the machine | 2026-12-29 | Fixes #2420; machine keys are created on first use (builds on ADR 014) |
| [079](079-recon-progress-and-answers-at-interface-14.md) | Recon progress and answers at cloud interface 14 | 2026-12-29 | Fixes #2422; per-agent recon progress and answers at cloud interface 14 (amends ADR 054) |
| [080](080-getting-started-is-one-list-of-steps.md) | Getting started is one list of steps | 2026-12-29 | Fixes #2435; one six-step getting-started flow shared by the terminal and the local dashboard |
| [081](081-fast-reports-while-now-is-open.md) | Fast reports while Now is open | 2026-12-29 | Fixes #2506; fast reports at cloud interface 15 (builds on ADR 079) |
| [082](082-a-review-advises-the-protocol-blocks.md) | A review advises; the protocol blocks | 2026-12-30 | Fixes #2582; `snodo review` gives advice without a protocol while `snodo validate` alone blocks |
| [083](083-an-orchestrator-asks-the-person.md) | An orchestrator asks the person | 2026-12-31 | Fixes #2634; requests live in the session checkpoint under `operator_requests` (builds on ADR 014) |
| [084](084-a-running-review-is-reported-like-a-recon.md) | A running review is reported like a recon | 2026-12-31 | Fixes #2658; running reviews at cloud interface 16 (builds on ADR 054, 079 and 081; amends ADR 082) |
| [085](085-agents-read-the-rules-of-decisions.md) | Agents read the rules of decisions | 2027-01-01 | Fixes #2702; decision rules collected into `adr_protocol_rules.yml` and linked from the protocol (amends ADR 021 and 059) |
| [086](086-a-review-checks-the-finished-ticket.md) | A review checks the finished ticket | 2027-01-01 | Fixes #2774; post-test `review` check blocks a missing part or promised new file and sends first-round findings to the coder once (builds on and amends ADR 028 and 082) |
