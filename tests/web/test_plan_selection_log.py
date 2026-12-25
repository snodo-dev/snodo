from snodo.infrastructure.plan_selection_log import inline_selection


EVIDENCE = '\n'.join([
    'Base branch: main',
    'Plan: dispatch-core',
    '',
    'Wave 4:',
    '  [4.1_core-client] executing...',
    'coder model: opencode-cli/deepseek/deepseek-flash (source: default)',
    '  Validating (pre-execute): security, architecture, adr, meta-spec',
    '    security: model selected m5/mistral5-nano (decided_by=jev, p=0.61, runner_up=ocgo/deepseek-v4.1-flash (p=0.37))',
    '    architecture: model selected ocgo/deepseek-v4.1-flash (decided_by=jev, p=0.53, runner_up=m5/mistral5-nano (p=0.45))',
    '  Post-validating: quality, acceptance',
    '    quality: model selected m5/mistral5-nano (decided_by=jev, p=0.56, runner_up=ocgo/deepseek-v4.1-flash (p=0.42))',
    '  [4.1_core-client] completed in 13m 33.4s (started 2026-12-24 09:49:18, finished 2026-12-24 10:01:35)',
    'Wave 4 total: 13m 33.4s',
    'Wave 5:',
    'coder model: opencode-cli/deepseek/deepseek-flash (source: default)',
    '  [5.1_core-barrel-readme] executing (job j_9f77195631ce)...',
])


def test_inline_ticket_choices_are_read():
    assert inline_selection(EVIDENCE, 'dispatch-core') == {
        '4.1_core-client': {
            'security': {'model': 'm5/mistral5-nano', 'decided_by': 'jev', 'probability': 0.61},
            'architecture': {'model': 'ocgo/deepseek-v4.1-flash', 'decided_by': 'jev', 'probability': 0.53},
            'quality': {'model': 'm5/mistral5-nano', 'decided_by': 'jev', 'probability': 0.56},
        }
    }


def test_ticket_with_job_reference_is_ignored():
    log = '\n'.join([
        'Plan: plan',
        'Wave 1:',
        '  [1.1_a] executing (job j_1)...',
        '    security: model selected qwen4 (decided_by=jev, p=0.85)',
    ])
    assert inline_selection(log, 'plan') == {}


def test_other_plan_header_returns_empty():
    log = '\n'.join([
        'Plan: other',
        '  [1.1_a] executing...',
        '    security: model selected qwen4 (decided_by=jev)',
    ])
    assert inline_selection(log, 'plan') == {}


def test_second_segment_replaces_first_for_same_ticket():
    log = '\n'.join([
        'Plan: plan',
        '  [1.1_a] executing...',
        '    security: model selected old (decided_by=jev, p=0.5)',
        'unmerged branch found; attempting fast-path merge',
        '  [1.1_a] executing...',
        '    adr: model selected new (decided_by=default)',
    ])
    assert inline_selection(log, 'plan') == {
        '1.1_a': {'adr': {'model': 'new', 'decided_by': 'default', 'probability': None}}
    }


def test_segment_ends_at_next_marker_wave_line_and_end_of_text():
    log = '\n'.join([
        'Plan: plan',
        'Wave 1:',
        '  [1.1_a] executing...',
        '    security: model selected first (decided_by=jev)',
        '  [1.2_b] completed in 1s',
        '    adr: model selected leaked (decided_by=jev)',
        '  [1.3_c] executing...',
        '    review: model selected at-wave (decided_by=jev)',
        'Wave 2:',
        '    quality: model selected after-wave (decided_by=jev)',
        '  [1.4_d] executing...',
        '    meta: model selected at-end (decided_by=jev)',
    ])
    assert inline_selection(log, 'plan') == {
        '1.1_a': {'security': {'model': 'first', 'decided_by': 'jev', 'probability': None}},
        '1.3_c': {'review': {'model': 'at-wave', 'decided_by': 'jev', 'probability': None}},
        '1.4_d': {'meta': {'model': 'at-end', 'decided_by': 'jev', 'probability': None}},
    }


def test_later_line_replaces_earlier_choice_for_same_validator():
    log = '\n'.join([
        'Plan: plan',
        '  [1.1_a] executing...',
        '    security: model selected old (decided_by=jev, p=0.5)',
        '    adr: model selected kept (decided_by=jev)',
        '    security: model selected new (decided_by=default, p=0.9)',
    ])
    assert inline_selection(log, 'plan') == {
        '1.1_a': {
            'security': {'model': 'new', 'decided_by': 'default', 'probability': 0.9},
            'adr': {'model': 'kept', 'decided_by': 'jev', 'probability': None},
        }
    }


def test_empty_and_non_string_input_return_empty():
    assert inline_selection('', 'plan') == {}
    assert inline_selection(None, 'plan') == {}
    assert inline_selection(123, 'plan') == {}
    assert inline_selection('Plan: plan', None) == {}
    assert inline_selection('Plan: plan', 123) == {}
