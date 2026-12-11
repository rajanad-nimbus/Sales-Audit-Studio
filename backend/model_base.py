"""Shared SQLAlchemy registry and UTC timestamp utility."""

from datetime import UTC, datetime

from sqlalchemy.orm import DeclarativeBase


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


def business_date_check(table: str, column: str = "business_date", *, nullable: bool = False):
    """YYYY-MM-DD in shape and range, the same text in models and migrations.

    Postgres also runs a strict digit check in a trigger (migration 0187).
    """
    from sqlalchemy import CheckConstraint

    shape = (
        f"{column} LIKE '____-__-__' AND substr({column}, 1, 4) BETWEEN '0000' AND '9999' "
        f"AND substr({column}, 6, 2) BETWEEN '01' AND '12' "
        f"AND substr({column}, 9, 2) BETWEEN '01' AND '31'"
    )
    if nullable:
        shape = f"{column} IS NULL OR ({shape})"
    return CheckConstraint(shape, name=f"ck_{table}_{column}")
