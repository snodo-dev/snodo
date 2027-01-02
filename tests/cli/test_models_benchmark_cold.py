"""Cold contexts are independent, but each warm call repeats its session."""

from snodo.cli.commands import models_benchmark_context, models_benchmark_sizes


def test_cold_contexts_across_sessions_sizes_and_runs(monkeypatch):
    # A word counter keeps this test independent of provider tokenizers.
    original = models_benchmark_context.make_context_prefix
    monkeypatch.setattr(
        models_benchmark_context,
        "make_context_prefix",
        lambda model, size: original(model, size, lambda model, text: len(text.split())),
    )
    cold = []
    for _ in range(2):
        results, samples, _ = models_benchmark_sizes.collect_context_samples(
            "test/model", "answer this", [1000, 2000], 1, "default",
            lambda model, prompt: {"sent": prompt}, sessions=4,
        )
        assert len(results) == 16
        by_session = {}
        for sample in samples:
            key = (sample["context_tokens"], sample["session"])
            if sample["context_pass"] == "cold":
                by_session[key] = sample["sent"]
                cold.append(sample["sent"])
            else:
                assert sample["sent"] == by_session[key]
            assert sample["sent"].endswith("answer this")
    assert len(cold) == 16
    assert len({text.split(". ", 1)[0] for text in cold}) == 16
    assert all(len(text.split()) >= 980 for text in cold)


def test_adr_request_uses_same_fresh_context_for_warm(monkeypatch):
    monkeypatch.setattr(
        models_benchmark_context, "make_context_prefix",
        lambda model, size: models_benchmark_context.PARAGRAPH * 30,
    )
    cold = []
    for _ in range(2):
        results, samples, _ = models_benchmark_sizes.collect_context_samples(
            "test/model", "unused", [1000, 2000], 1, "adr-judge",
            lambda model, prompt, request: {
                "sent": request[0][-1]["content"], "tool_calls": []
            },
            sessions=4,
        )
        assert len(results) == 16
        by_session = {}
        for sample in samples:
            key = (sample["context_tokens"], sample["session"])
            if sample["context_pass"] == "cold":
                by_session[key] = sample["sent"]
                cold.append(sample["sent"])
            else:
                assert sample["sent"] == by_session[key]
            assert "Task ID:" in sample["sent"]
    assert len({text.split(" ", 1)[0] for text in cold}) == 16


def test_running_command_twice_sends_fresh_text(monkeypatch, capsys):
    monkeypatch.setattr(
        models_benchmark_context, "make_context_prefix",
        lambda model, size: models_benchmark_context.PARAGRAPH * 30,
    )
    calls = []

    def call(model, prompt):
        calls.append(prompt)
        return {"time_to_first_token": 1.0, "decode_tok_per_sec": 2.0,
                "overall_tok_per_sec": 2.0}

    for _ in range(2):
        assert models_benchmark_sizes.run_context_sizes(
            "test/model", "answer this", [1000], 1, "default", False, call
        ) == 0
    capsys.readouterr()
    assert calls[0] == calls[1] and calls[2] == calls[3]
    assert calls[0].split(". ", 1)[0] != calls[2].split(". ", 1)[0]


def test_cold_prefix_token_count_stays_close():
    import litellm

    model = "openai/gpt-4o"
    for size in (1000, 10000):
        old = models_benchmark_context.make_context_prefix(model, size)
        new = models_benchmark_context.make_cold_prefix(model, size)
        old_count = litellm.token_counter(model=model, text=old)
        new_count = litellm.token_counter(model=model, text=new)
        assert abs(old_count - new_count) <= 20
