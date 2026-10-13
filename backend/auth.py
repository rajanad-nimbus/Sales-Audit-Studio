"""Compatibility façade for authentication and authorization.

Feature code should import these contracts from ``apps.security.authentication``.
"""

from apps.security.authentication import (
    AUTH_ENABLED,
    IMPERSONABLE,
    ONTOLOGY_AUTH_URL,
    current_user,
    display_name,
    require_role,
    role_allowed,
)

__all__ = [
    "AUTH_ENABLED",
    "IMPERSONABLE",
    "ONTOLOGY_AUTH_URL",
    "current_user",
    "display_name",
    "require_role",
    "role_allowed",
]
