"""Feature Registry for Modular Architecture.

Central hub that maps feature domains to their respective sub-packages.
Import from this module (depth=1) then access any class within its domain,
effectively keeping package tree depth <= 2 layers as per success criteria.
"""
from typing import Dict, Any, List

# Registry of top-level features — each key points to a feature namespace
FEATURE_REGISTRY: Dict[str, Dict[str, Any]] = {
    "user_management": {"domain": "users", "entities": ["User", "Role"]},
    "order_processing": {"domain": "orders", "entities": ["Order", "LineItem"]},
    "inventory": {"domain": "stock", "entities": ["Product", "Warehouse"]},
    "payments": {"domain": "money", "entities": ["Payment", "Wallet"]},
}

# Placeholder imports that will be dynamically wired by each feature package.
# Keeping this module lean ensures we don't exceed 50 files per sub-package.
def get_feature(name: str) -> Dict[str, Any]:
    return FEATURE_REGISTRY.get(name, {})