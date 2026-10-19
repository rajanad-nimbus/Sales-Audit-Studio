"""Compatibility imports for SQLAlchemy models owned by backend feature apps.

Alembic imports this module to register every table on the shared declarative
base. Application code should import models from the feature that owns them.
"""

from apps.audit.models import (
    AuditEvent,
)
from apps.ingest.models import (
    ReconciliationMatch,
    ReconciliationPolicy,
    RegisterEvent,
    RegisterEventAdjustment,
    ShopifyReferenceStage,
    ShopifyReferenceSyncState,
    SourceFeedProfile,
    SourceRecord,
    SourceSetting,
    StorePosCutoff,
)
from apps.security.models import (
    UserPreference,
    UserRoleAssignment,
    UserSavedViews,
    VerifiedStoreUser,
)
from apps.system.models import (
    Connector,
    SystemOption,
)
from apps.transactions.models import (
    CanonicalTransaction,
    TransactionDiscount,
    TransactionLine,
    TransactionTax,
    TransactionTender,
)
from model_base import Base, utcnow

__all__ = [
    "Base",
    "utcnow",
    "AuditEvent",
    "ReconciliationMatch",
    "ReconciliationPolicy",
    "RegisterEvent",
    "RegisterEventAdjustment",
    "ShopifyReferenceStage",
    "ShopifyReferenceSyncState",
    "SourceFeedProfile",
    "SourceRecord",
    "SourceSetting",
    "StorePosCutoff",
    "UserPreference",
    "UserSavedViews",
    "UserRoleAssignment",
    "VerifiedStoreUser",
    "Connector",
    "SystemOption",
    "CanonicalTransaction",
    "TransactionDiscount",
    "TransactionLine",
    "TransactionTax",
    "TransactionTender",
]
