"""Data-only integration contracts.

This package intentionally has no imports from plugin, provider, or runtime
layers. Its definitions are plain data so surfaces can consume contracts
without loading integrations.
"""

from snodo.integrations.contracts import (
    CategoryDefinition,
    IntegrationContractError,
    OperationDefinition,
    categories,
    get_category,
    get_operation,
    require_operation,
)

__all__ = [
    "CategoryDefinition",
    "IntegrationContractError",
    "OperationDefinition",
    "categories",
    "get_category",
    "get_operation",
    "require_operation",
]
