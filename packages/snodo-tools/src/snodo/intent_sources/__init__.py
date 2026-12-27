"""Optional intent-source plugins for reading open items into Snodo."""

from pkgutil import extend_path

__path__ = extend_path(__path__, __name__)

from snodo.intent_sources.base import IntentSource, IntentSourceError, SourceItem
from snodo.intent_sources.registry import IntentSourceRegistry

__all__ = [
    "IntentSource",
    "IntentSourceError",
    "IntentSourceRegistry",
    "SourceItem",
]
