"""Characterization tests for snodo/mcp/recon_handlers.py (14% → ~95%).

Pins ReconToolHandler.handle_recon, handle_get_recon_status,
handle_get_recon_results — all success + guard branches.
"""

from unittest.mock import patch

import pytest
from snodo.mcp.recon_handlers import ReconToolHandler
from snodo.mcp.server import MCPError
from snodo.mcp.tools import TOOL_REGISTRY
from snodo.recon import ReconError


def _handler():
    return ReconToolHandler("/tmp/project")


class TestReconSchema:
    def test_agents_carries_no_schema_default(self):
        """A schema default would erase the difference between a caller that
        named an agent and one that named none — MCP clients materialise it."""
        agents = TOOL_REGISTRY["recon"]["inputSchema"]["properties"]["agents"]
        assert "default" not in agents


# ---------------------------------------------------------------------------
# handle_recon — guard branches
# ---------------------------------------------------------------------------

class TestHandleRecon:
    def test_unconfigured_budgets_use_shared_recon_defaults(self):
        from snodo.recon import (
            RECON_DEFAULT_DEADLINE_SECONDS,
            RECON_DEFAULT_MAX_TOKENS,
            RECON_DEFAULT_MAX_TOOL_TURNS,
        )

        with patch("snodo.config.ConfigManager") as MockCM, \
             patch("snodo.recon.ReconManager") as MockRM:
            MockCM.return_value.load.return_value = {"llm": {"recon": {}}}
            MockRM.return_value.submit.return_value = "recon-default"
            _handler().handle_recon({"query": "q", "paths": ["./"]})
        assert MockRM.return_value.submit.call_args.kwargs == {
            "max_tool_turns": RECON_DEFAULT_MAX_TOOL_TURNS,
            "max_tokens": RECON_DEFAULT_MAX_TOKENS,
            "deadline_seconds": RECON_DEFAULT_DEADLINE_SECONDS,
        }

    def test_missing_query_raises(self):
        with pytest.raises(MCPError, match="requires query"):
            _handler().handle_recon({})

    def test_empty_query_raises(self):
        with pytest.raises(MCPError, match="requires query"):
            _handler().handle_recon({"query": ""})

    def test_empty_paths_raises(self):
        with pytest.raises(MCPError, match="requires paths"):
            _handler().handle_recon({"query": "find auth", "paths": []})

    def test_paths_not_list_raises(self):
        with pytest.raises(MCPError, match="requires paths"):
            _handler().handle_recon({"query": "find auth", "paths": "./"})

    def test_success_returns_recon_id(self):
        handler = _handler()
        with patch("snodo.config.ConfigManager") as MockCM, \
             patch("snodo.recon.ReconManager") as MockRM, \
             patch("snodo.recon.resolve_recon_agents_with_notice") as mock_rra:
            MockCM.return_value.load.return_value = {
                "llm": {"recon": {"models": ["default"], "num_agents": 1}}
            }
            mock_rra.return_value = ([["default"]], None)
            MockRM.return_value.submit.return_value = "recon-abc123"
            result = handler.handle_recon({"query": "find auth code", "paths": ["./"]})
        assert result["recon_id"] == "recon-abc123"
        assert result["status"] == "running"
        assert result["query"] == "find auth code"
        assert "agents" in result
        assert result["agent_count"] == 1

    def test_recon_error_wrapped_as_mcp_error(self):
        handler = _handler()
        with patch("snodo.config.ConfigManager") as MockCM, \
             patch("snodo.recon.ReconManager") as MockRM, \
             patch("snodo.recon.resolve_recon_agents_with_notice") as mock_rra:
            MockCM.return_value.load.return_value = {}
            mock_rra.return_value = ([["default"]], None)
            MockRM.return_value.submit.side_effect = ReconError("submit failed")
            with pytest.raises(MCPError, match="submit failed"):
                handler.handle_recon({"query": "find auth", "paths": ["./"]})

    def test_explicit_agents_passed_through(self):
        """agents list in arguments is forwarded to resolve_recon_agents."""
        handler = _handler()
        with patch("snodo.config.ConfigManager") as MockCM, \
             patch("snodo.recon.ReconManager") as MockRM, \
             patch("snodo.recon.resolve_recon_agents_with_notice") as mock_rra:
            MockCM.return_value.load.return_value = {}
            mock_rra.return_value = ([["claude-sonnet"], ["gemini"]], None)
            MockRM.return_value.submit.return_value = "recon-xy"
            handler.handle_recon({
                "query": "what is X",
                "paths": ["./src"],
                "agents": ["claude-sonnet", "gemini"],
            })
        # explicit_agents kwarg should have been non-None
        call_kwargs = mock_rra.call_args[1]
        assert call_kwargs["explicit_agents"] == ["claude-sonnet", "gemini"]

    def test_num_agents_forwarded(self):
        handler = _handler()
        with patch("snodo.config.ConfigManager") as MockCM, \
             patch("snodo.recon.ReconManager") as MockRM, \
             patch("snodo.recon.resolve_recon_agents_with_notice") as mock_rra:
            MockCM.return_value.load.return_value = {}
            mock_rra.return_value = ([["m1"], ["m2"], ["m3"]], None)
            MockRM.return_value.submit.return_value = "recon-3"
            handler.handle_recon({"query": "q", "paths": ["./"], "num_agents": 3})
        call_kwargs = mock_rra.call_args[1]
        assert call_kwargs["requested_n"] == 3

    def test_omitting_agents_uses_the_configured_recon_models(self):
        """A caller that names no agent is passed no explicit agents, so the
        resolver reaches llm.recon.models rather than a default it did not
        choose."""
        handler = _handler()
        with patch("snodo.config.ConfigManager") as MockCM, \
             patch("snodo.recon.ReconManager") as MockRM:
            MockCM.return_value.load.return_value = {
                "llm": {"recon": {"models": ["m1", "m2"], "num_agents": 1,
                                   "max_tool_turns": 31, "max_tokens": 3600}}
            }
            MockRM.return_value.submit.return_value = "recon-cfg"
            result = handler.handle_recon({"query": "q", "paths": ["./"]})
        submitted = MockRM.return_value.submit.call_args[0]
        assert submitted[2] == [["m1", "m2"]]
        assert MockRM.return_value.submit.call_args.kwargs == {
            "max_tool_turns": 31, "max_tokens": 3600, "deadline_seconds": 300,
        }
        assert result["agents"] == ["m1"]

    def test_missing_models_reports_actual_agent_count_and_config_key(self):
        handler = _handler()
        with patch("snodo.config.ConfigManager") as MockCM, \
             patch("snodo.recon.ReconManager") as MockRM:
            MockCM.return_value.load.return_value = {
                "llm": {"recon": {"models": [], "num_agents": 1}}
            }
            MockRM.return_value.submit.return_value = "recon-single"
            result = handler.handle_recon({
                "query": "q", "paths": ["./"], "num_agents": 3,
            })
        assert result["agent_count"] == 1
        assert "Requested 3 agents, but 1 ran" in result["agent_count_notice"]
        assert "llm.recon.models" in result["agent_count_notice"]

    def test_fewer_configured_models_reports_actual_agent_count(self):
        handler = _handler()
        with patch("snodo.config.ConfigManager") as MockCM, \
             patch("snodo.recon.ReconManager") as MockRM:
            MockCM.return_value.load.return_value = {
                "llm": {"recon": {"models": ["m1", "m2"], "num_agents": 1}}
            }
            MockRM.return_value.submit.return_value = "recon-two"
            result = handler.handle_recon({
                "query": "q", "paths": ["./"], "num_agents": 3,
            })
        assert result["agent_count"] == 2
        assert "Requested 3 agents, but 2 ran" in result["agent_count_notice"]

    def test_naming_agents_uses_those(self):
        handler = _handler()
        with patch("snodo.config.ConfigManager") as MockCM, \
             patch("snodo.recon.ReconManager") as MockRM:
            MockCM.return_value.load.return_value = {
                "llm": {"recon": {"models": ["m1", "m2"], "num_agents": 1}}
            }
            MockRM.return_value.submit.return_value = "recon-named"
            result = handler.handle_recon({
                "query": "q", "paths": ["./"],
                "agents": ["claude-sonnet", "gemini"],
            })
        submitted = MockRM.return_value.submit.call_args[0]
        assert submitted[2] == [["claude-sonnet"], ["gemini"]]
        assert result["agents"] == ["claude-sonnet", "gemini"]


# ---------------------------------------------------------------------------
# handle_get_recon_status — guard + success + error
# ---------------------------------------------------------------------------

class TestHandleGetReconStatus:
    def test_missing_recon_id_raises(self):
        with pytest.raises(MCPError, match="requires recon_id"):
            _handler().handle_get_recon_status({})

    def test_empty_recon_id_raises(self):
        with pytest.raises(MCPError, match="requires recon_id"):
            _handler().handle_get_recon_status({"recon_id": ""})

    def test_success_returns_status_dict(self):
        handler = _handler()
        with patch("snodo.recon.ReconManager") as MockRM:
            MockRM.return_value.get_status.return_value = {
                "status": "running",
                "recon_id": "recon-001",
                "agents": 2,
                "results": [{"agent": "finished", "result": "answer"}],
                "pending_agents": ["pending"],
            }
            result = handler.handle_get_recon_status({"recon_id": "recon-001"})
        assert result["status"] == "running"
        assert result["results"][0]["result"] == "answer"
        assert result["pending_agents"] == ["pending"]
        MockRM.return_value.get_status.assert_called_once_with("recon-001")

    def test_recon_error_wrapped(self):
        handler = _handler()
        with patch("snodo.recon.ReconManager") as MockRM:
            MockRM.return_value.get_status.side_effect = ReconError("not found")
            with pytest.raises(MCPError, match="not found"):
                handler.handle_get_recon_status({"recon_id": "bad-id"})


# ---------------------------------------------------------------------------
# handle_get_recon_results — guard + success + error
# ---------------------------------------------------------------------------

class TestHandleGetReconResults:
    def test_missing_recon_id_raises(self):
        with pytest.raises(MCPError, match="requires recon_id"):
            _handler().handle_get_recon_results({})

    def test_empty_recon_id_raises(self):
        with pytest.raises(MCPError, match="requires recon_id"):
            _handler().handle_get_recon_results({"recon_id": ""})

    def test_success_returns_results(self):
        handler = _handler()
        expected = {
            "recon_id": "recon-001",
            "status": "complete",
            "results": [{"agent": "default", "text": "found auth in auth.py"}],
        }
        with patch("snodo.recon.ReconManager") as MockRM:
            MockRM.return_value.get_results.return_value = expected
            result = handler.handle_get_recon_results({"recon_id": "recon-001"})
        assert result == expected

    def test_recon_error_wrapped(self):
        handler = _handler()
        with patch("snodo.recon.ReconManager") as MockRM:
            MockRM.return_value.get_results.side_effect = ReconError("not complete yet")
            with pytest.raises(MCPError, match="not complete yet"):
                handler.handle_get_recon_results({"recon_id": "recon-002"})


class TestReconModelSelection:
    def _run(self, *, selection=None, lanes=None, arguments=None, chooser=None, protocol_error=None, package_unavailable=False, append_writer=None, project_root="/tmp/project"):
        from types import SimpleNamespace
        from unittest.mock import Mock
        import sys

        lanes = lanes if lanes is not None else [["m1", "m2", "m3"]]
        choice = chooser or Mock(return_value=SimpleNamespace(
            model="m2", decided_by="jev", probability=0.8, reason="best"
        ))
        package = type(sys)("snodo_validator_tool_jev")
        selector_module = type(sys)("snodo_validator_tool_jev.selector")
        selector_module.choose_model = choice
        package.selector = selector_module
        with patch("snodo.config.ConfigManager") as MockCM, \
             patch("snodo.recon.ReconManager") as MockRM, \
             patch("snodo.recon.resolve_recon_agents_with_notice", return_value=(lanes, None)), \
             patch("snodo.model_selection_config.load_protocol") as load_protocol, \
             patch("snodo.config.ConfigManager.get_model_selection", return_value=None), \
             patch.dict(sys.modules, {"snodo_validator_tool_jev": None, "snodo_validator_tool_jev.selector": None} if package_unavailable else {"snodo_validator_tool_jev": package,
                                      "snodo_validator_tool_jev.selector": selector_module}):
            MockCM.return_value.load.return_value = {"llm": {"recon": {"models": ["m1", "m2", "m3"]}}}
            MockRM.return_value.submit.return_value = "recon-test"
            if protocol_error:
                load_protocol.side_effect = protocol_error
            else:
                load_protocol.return_value = SimpleNamespace(model_selection=selection) if selection else None
            if append_writer is not None:
                with patch("snodo.infrastructure.model_selection_shadow.append_record", side_effect=append_writer):
                    result = ReconToolHandler(project_root).handle_recon({"query": "query text", "paths": ["./"], **(arguments or {})})
            else:
                result = ReconToolHandler(project_root).handle_recon({"query": "query text", "paths": ["./"], **(arguments or {})})
            submitted = MockRM.return_value.submit.call_args.args[2]
        return choice, submitted, result

    def test_selected_model_heads_failover_chain(self):
        from types import SimpleNamespace
        choice, submitted, _ = self._run(selection=SimpleNamespace(selector="jev", applied_to=["recon"], objective="quality"))
        assert choice.call_count == 1
        assert choice.call_args.args == (["m1", "m2", "m3"], "quality", "query text")
        assert submitted == [["m2", "m1", "m3"]]

    @pytest.mark.parametrize("selection,lanes,arguments", [
        (None, [["m1", "m2", "m3"]], {}),
        ("no-selector", [["m1", "m2", "m3"]], {}),
        ("not-recon", [["m1", "m2", "m3"]], {}),
        ("recon", [["m1"], ["m2"]], {"agents": ["m1", "m2"]}),
        ("recon", [["m1"]], {}),
    ])
    def test_selection_gates_do_not_call_chooser(self, selection, lanes, arguments):
        from types import SimpleNamespace
        if selection == "no-selector":
            selection = SimpleNamespace(selector=None, applied_to=["recon"], objective="balanced")
        elif selection == "not-recon":
            selection = SimpleNamespace(selector="jev", applied_to=["adr"], objective="balanced")
        elif selection == "recon":
            selection = SimpleNamespace(selector="jev", applied_to=["recon"], objective="balanced")
        choice, _, _ = self._run(selection=selection, lanes=lanes, arguments=arguments)
        choice.assert_not_called()

    def test_missing_or_unreadable_protocol_does_not_error(self):
        for error in (FileNotFoundError(), ValueError("bad yaml")):
            choice, submitted, _ = self._run(protocol_error=error)
            choice.assert_not_called()
            assert submitted == [["m1", "m2", "m3"]]

    def test_excluded_model_is_not_offered(self):
        from types import SimpleNamespace
        chooser = __import__("unittest.mock", fromlist=["Mock"]).Mock(return_value=SimpleNamespace(
            model="m2", decided_by="jev", probability=0.8, reason="best"
        ))
        _, submitted, _ = self._run(
            selection=SimpleNamespace(selector="jev", applied_to=["recon"], objective="quality"),
            lanes=[["m1", "luna-model", "m2"]], chooser=chooser,
        )
        assert chooser.call_args.args[0] == ["m1", "m2"]
        assert submitted == [["m2", "m1", "luna-model"]]

    def test_default_chooser_result_warns_and_keeps_configured_order(self, capsys):
        from types import SimpleNamespace
        from unittest.mock import Mock
        chooser = Mock(return_value=SimpleNamespace(
            model="m2", decided_by="default", probability=None, reason="fallback"
        ))
        _, submitted, _ = self._run(
            selection=SimpleNamespace(selector="jev", applied_to=["recon"], objective="balanced"),
            chooser=chooser,
        )
        assert submitted == [["m1", "m2", "m3"]]
        assert "Warning:" in capsys.readouterr().err

    def test_missing_jev_package_warns_and_keeps_order(self, capsys):
        from types import SimpleNamespace
        choice, submitted, _ = self._run(
            selection=SimpleNamespace(selector="jev", applied_to=["recon"], objective="balanced"),
            package_unavailable=True,
        )
        choice.assert_not_called()
        assert submitted == [["m1", "m2", "m3"]]
        assert "Warning:" in capsys.readouterr().err

    def test_shadow_records_both_picks_without_changing_order(self, tmp_path):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        selection = SimpleNamespace(selector="jev", applied_to=["recon"], objective="quality", scorer="shadow")
        chooser = Mock(return_value=SimpleNamespace(model="m2", decided_by="jev", probability=0.8, reason=""))
        with patch("snodo.infrastructure.model_history.get_model_history", return_value=[]), \
             patch("snodo.infrastructure.model_scorer.score_models", return_value=SimpleNamespace(pick="m1", abstained=False, reason="", scores={"m1": 1, "m2": 0})), \
             patch("snodo.infrastructure.model_selection_shadow.append_record") as append:
            choice, submitted, result = self._run(selection=selection, chooser=chooser)
        assert submitted == [["m2", "m1", "m3"]]
        assert result["agents"] == ["m2"]
        append.assert_called_once()
        record = append.call_args.args[0]
        assert record["subject_id"] == "recon-test"
        assert record["jev_pick"] == "m2"
        assert record["scorer_pick"] == "m1"
        assert record["jev_decided_by"] == "jev"

    @pytest.mark.parametrize("decided_by,abstained,expected", [("default", False, "no_jev"), ("jev", True, "abstain")])
    def test_shadow_records_default_and_abstention(self, decided_by, abstained, expected):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        selection = SimpleNamespace(selector="jev", applied_to=["recon"], objective="quality", scorer="shadow")
        chooser = Mock(return_value=SimpleNamespace(model="m1", decided_by=decided_by, probability=None, reason="fallback"))
        with patch("snodo.infrastructure.model_history.get_model_history", return_value=[]), \
             patch("snodo.infrastructure.model_scorer.score_models", return_value=SimpleNamespace(pick=None, abstained=abstained, reason="not enough data", scores={})), \
             patch("snodo.infrastructure.model_selection_shadow.append_record") as append:
            _, submitted, result = self._run(selection=selection, chooser=chooser)
        assert submitted == [["m1", "m2", "m3"]]
        assert result["recon_id"] == "recon-test"
        assert append.call_args.args[0]["jev_decided_by"] == decided_by
        assert append.call_args.args[0]["scorer_abstained"] is abstained

    def test_shadow_failure_warns_once_and_preserves_result(self, capsys):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        selection = SimpleNamespace(selector="jev", applied_to=["recon"], objective="quality", scorer="shadow")
        chooser = Mock(return_value=SimpleNamespace(model="m2", decided_by="jev", probability=0.8, reason=""))
        with patch("snodo.infrastructure.model_history.get_model_history", side_effect=RuntimeError("broken")):
            _, submitted, result = self._run(selection=selection, chooser=chooser)
        assert submitted == [["m2", "m1", "m3"]]
        assert result["agents"] == ["m2"]
        assert capsys.readouterr().err.count("Warning:") == 1

    @pytest.mark.parametrize("decided_by,scorer_pick,abstained,agreement", [
        ("jev", "m2", False, "agree"),
        ("jev", "m1", False, "disagree"),
        ("jev", None, True, "abstain"),
        ("default", "m1", False, "no_jev"),
    ])
    def test_shadow_writer_persists_expected_agreement(self, tmp_path, decided_by, scorer_pick, abstained, agreement):
        import json
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from snodo.infrastructure.model_selection_shadow import append_record

        selection = SimpleNamespace(selector="jev", applied_to=["recon"], objective="quality", scorer="shadow")
        chooser = Mock(return_value=SimpleNamespace(model="m2", decided_by=decided_by, probability=0.8, reason=""))
        path = tmp_path / ".snodo" / "model_selection_shadow.jsonl"
        def writer(record, _path):
            return append_record(record, path)
        scored = SimpleNamespace(pick=scorer_pick, abstained=abstained, reason="score", scores={})
        with patch("snodo.infrastructure.model_history.get_model_history", return_value=[]), \
             patch("snodo.infrastructure.model_scorer.score_models", return_value=scored):
            self._run(selection=selection, chooser=chooser, append_writer=writer, project_root=str(tmp_path))
        row = json.loads(path.read_text().splitlines()[0])
        assert row["jev_pick"] == "m2"
        assert row["scorer_pick"] == scorer_pick
        assert row["agreement"] == agreement

    @pytest.mark.parametrize("selection,lanes,arguments", [
        (None, [["m1", "m2"]], {}),
        ("off", [["m1", "m2"]], {}),
        ("not-applied", [["m1", "m2"]], {}),
        ("shadow", [["m1"], ["m2"]], {"agents": ["m1", "m2"]}),
        ("shadow", [["m1"]], {}),
    ])
    def test_shadow_append_is_gated(self, selection, lanes, arguments):
        from types import SimpleNamespace
        from unittest.mock import Mock
        if selection == "off":
            selection = SimpleNamespace(selector="jev", applied_to=["recon"], objective="quality", scorer="off")
        elif selection == "not-applied":
            selection = SimpleNamespace(selector="jev", applied_to=["adr"], objective="quality", scorer="shadow")
        elif selection == "shadow":
            selection = SimpleNamespace(selector="jev", applied_to=["recon"], objective="quality", scorer="shadow")
        writer = Mock()
        self._run(selection=selection, lanes=lanes, arguments=arguments, append_writer=writer)
        writer.assert_not_called()

    @pytest.mark.parametrize("failure", ["scorer", "writer"])
    def test_shadow_failures_do_not_change_recon(self, capsys, failure):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        selection = SimpleNamespace(selector="jev", applied_to=["recon"], objective="quality", scorer="shadow")
        chooser = Mock(return_value=SimpleNamespace(model="m2", decided_by="jev", probability=0.8, reason=""))
        patches = []
        if failure == "scorer":
            patches.append(patch("snodo.infrastructure.model_scorer.score_models", side_effect=RuntimeError("bad scorer")))
        with patch("snodo.infrastructure.model_history.get_model_history", return_value=[]), \
             patch("snodo.infrastructure.model_selection_shadow.append_record", side_effect=RuntimeError("bad writer") if failure == "writer" else None):
            for p in patches:
                p.start()
            try:
                _, submitted, result = self._run(selection=selection, chooser=chooser)
            finally:
                for p in patches:
                    p.stop()
        assert submitted == [["m2", "m1", "m3"]]
        assert result["agents"] == ["m2"]
        assert capsys.readouterr().err.count("Warning:") == 1


def test_num_agents_fanout_with_larger_pool_calls_chooser_once():
    from types import SimpleNamespace
    from unittest.mock import Mock

    chooser = Mock(return_value=SimpleNamespace(
        model="m2", decided_by="jev", probability=0.8, reason="ranked"
    ))
    choice, submitted, result = TestReconModelSelection()._run(
        selection=SimpleNamespace(selector="jev", applied_to=["recon"], objective="balanced"),
        lanes=[["m1"], ["m2"]], arguments={"num_agents": 2}, chooser=chooser,
    )
    choice.assert_called_once()
    assert submitted == [["m1"], ["m2"]]
    assert result["agent_count"] == 2


def test_reasoning_effort_is_forwarded_to_recon_manager():
    with patch("snodo.config.ConfigManager") as MockCM, \
         patch("snodo.recon.ReconManager") as MockRM, \
         patch("snodo.recon.resolve_recon_agents_with_notice", return_value=([["default"]], None)), \
         patch("snodo.recon_model_selection.select_recon_model", return_value={}), \
         patch("snodo.recon_model_selection.record_recon_shadow"):
        MockCM.return_value.load.return_value = {
            "llm": {"recon": {"models": ["default"], "reasoning_effort": "high"}}
        }
        MockRM.return_value.submit.return_value = "recon-effort"
        _handler().handle_recon({"query": "q", "paths": ["./"]})

    assert MockRM.return_value.submit.call_args.kwargs["reasoning_effort"] == "high"
