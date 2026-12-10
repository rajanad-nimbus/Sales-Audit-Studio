"""Add stable sales audit-style identifiers to total definitions."""

import hashlib
import re

import sqlalchemy as sa
from alembic import context, op

revision = "0157"
down_revision = "0156"
branch_labels = None
depends_on = None


def _candidate(name: str) -> str:
    compact = re.sub(r"[^A-Z0-9]", "", name.upper()) or "TOTAL"
    if len(compact) > 10:
        digest = hashlib.md5(name.lower().encode()).hexdigest()[:4].upper()
        compact = f"{compact[:6]}{digest}"
    return compact[:10]


_OFFLINE_BACKFILL = r"""
DO $$
DECLARE
    total_row RECORD;
    compact_name TEXT;
    candidate_id TEXT;
    digest TEXT;
    collision_salt INTEGER;
BEGIN
    FOR total_row IN
        SELECT DISTINCT name FROM audit_total_definitions ORDER BY name
    LOOP
        compact_name := regexp_replace(upper(total_row.name), '[^A-Z0-9]', '', 'g');
        IF compact_name = '' THEN
            compact_name := 'TOTAL';
        END IF;
        IF length(compact_name) > 10 THEN
            candidate_id := left(compact_name, 6) || upper(left(md5(lower(total_row.name)), 4));
        ELSE
            candidate_id := compact_name;
        END IF;

        IF EXISTS (
            SELECT 1 FROM audit_total_definitions
            WHERE total_id = candidate_id AND lower(name) <> lower(total_row.name)
        ) THEN
            candidate_id := left(candidate_id, 5) || upper(left(md5(lower(total_row.name)), 5));
            collision_salt := 0;
            WHILE EXISTS (
                SELECT 1 FROM audit_total_definitions
                WHERE total_id = candidate_id AND lower(name) <> lower(total_row.name)
            ) LOOP
                collision_salt := collision_salt + 1;
                digest := upper(left(md5(lower(total_row.name) || ':' || collision_salt::TEXT), 5));
                candidate_id := left(regexp_replace(upper(total_row.name), '[^A-Z0-9]', '', 'g'), 5) || digest;
                IF left(candidate_id, 5) = '' THEN
                    candidate_id := 'TOTAL' || digest;
                END IF;
            END LOOP;
        END IF;

        UPDATE audit_total_definitions
        SET total_id = candidate_id
        WHERE name = total_row.name;
    END LOOP;
END $$;
"""


def upgrade() -> None:
    op.add_column("audit_total_definitions", sa.Column("total_id", sa.String(length=10)))
    if context.is_offline_mode():
        op.execute(_OFFLINE_BACKFILL)
        op.create_index(
            "ix_audit_total_definitions_total_id",
            "audit_total_definitions",
            ["total_id"],
        )
        return

    connection = op.get_bind()
    names = (
        connection.execute(
            sa.text("SELECT DISTINCT name FROM audit_total_definitions ORDER BY name")
        )
        .scalars()
        .all()
    )
    used: dict[str, str] = {}
    for name in names:
        total_id = _candidate(name)
        if total_id in used and used[total_id].casefold() != name.casefold():
            digest = hashlib.md5(name.lower().encode()).hexdigest().upper()
            total_id = f"{total_id[:5]}{digest[:5]}"
            salt = 0
            while total_id in used and used[total_id].casefold() != name.casefold():
                salt += 1
                digest = hashlib.md5(f"{name.lower()}:{salt}".encode()).hexdigest().upper()
                total_id = f"{_candidate(name)[:5]}{digest[:5]}"
        used[total_id] = name
        connection.execute(
            sa.text("UPDATE audit_total_definitions SET total_id = :total_id WHERE name = :name"),
            {"total_id": total_id, "name": name},
        )
    op.create_index(
        "ix_audit_total_definitions_total_id",
        "audit_total_definitions",
        ["total_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_audit_total_definitions_total_id", table_name="audit_total_definitions")
    op.drop_column("audit_total_definitions", "total_id")
