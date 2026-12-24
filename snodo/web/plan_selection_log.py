"""Read validator selections for tickets run inline inside a plan job log."""

from importlib import import_module
import io
import re

_TICKET = re.compile(r"^  \[(?P<id>[0-9]+\.[0-9]+_[A-Za-z0-9_-]+)\] (?P<text>.*)$")
_PLAN_PREFIX = "Plan: "
_HEADER_LINES = 20
_EXECUTING = "executing..."


def _selection(line, parse):
    chosen = {}
    for entry in parse(line):
        if entry['state'] == 'selecting' and entry['model'] is not None:
            chosen[entry['validator_id']] = {
                'model': entry['model'], 'decided_by': entry['decided_by'],
                'probability': entry['probability'],
            }
    return chosen


def inline_selection(text, plan_name):
    """Return validator selections for inline tickets in a matching plan log."""
    if not isinstance(text, str) or not isinstance(plan_name, str):
        return {}
    try:
        parse = import_module('snodo.dashboard.snapshot_runs').parse_validator_progress
        header = _PLAN_PREFIX + plan_name
        found = False
        result = {}
        ticket = None
        selected = None
        for number, raw in enumerate(io.StringIO(text)):
            line = raw.rstrip('\r\n')
            if number < _HEADER_LINES and line == header:
                found = True
            marker = _TICKET.match(line)
            if marker:
                if ticket is not None:
                    result[ticket] = selected
                    ticket = None
                    selected = None
                if marker.group('text').strip() == _EXECUTING:
                    ticket = marker.group('id')
                    selected = {}
                continue
            if line.startswith('Wave '):
                if ticket is not None:
                    result[ticket] = selected
                    ticket = None
                    selected = None
                continue
            if ticket is not None:
                selected.update(_selection(line, parse))
        if ticket is not None:
            result[ticket] = selected
        return result if found else {}
    except Exception:
        return {}
