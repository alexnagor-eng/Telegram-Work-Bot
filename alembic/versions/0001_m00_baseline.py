"""Create the empty M00 infrastructure baseline.

Revision ID: 0001_m00_baseline
Revises:
Create Date: 2026-09-05 00:00:00
"""

from collections.abc import Sequence

revision: str = "0001_m00_baseline"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Record the infrastructure baseline without introducing M01 tables."""


def downgrade() -> None:
    """The M00 baseline has no database objects to remove."""
