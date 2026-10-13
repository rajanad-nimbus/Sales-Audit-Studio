"""Compatibility imports for SQLAlchemy models owned by backend feature apps.

Alembic imports this module to register every table on the shared declarative
base. Application code should import models from the feature that owns them.
"""

from apps.security.models import (
    UserPreference,
    UserRoleAssignment,
    UserSavedViews,
    VerifiedStoreUser,
)
from model_base import Base, utcnow

__all__ = [
    "Base",
    "utcnow",
    "UserPreference",
    "UserSavedViews",
    "UserRoleAssignment",
    "VerifiedStoreUser",
]
