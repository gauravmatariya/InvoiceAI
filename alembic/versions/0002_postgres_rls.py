"""postgres_rls

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-26 11:16:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TENANT_TABLES = [
    "memberships",
    "suppliers",
    "vendor_aliases",
    "saved_spreadsheet_mappings",
    "tolerance_policies",
    "reconciliation_batches",
    "source_files",
    "extraction_versions",
    "document_headers",
    "document_lines",
    "purchase_orders",
    "purchase_order_lines",
    "receipt_events",
    "invoices",
    "match_runs",
    "allocations",
    "exception_cases",
    "decisions",
    "audit_events",
    "import_jobs",
]


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation_{table} ON {table}
            USING (
                current_setting('app.current_org_id', true) IS NULL
                OR current_setting('app.current_org_id', true) = ''
                OR organization_id = current_setting('app.current_org_id', true)
            )
            WITH CHECK (
                current_setting('app.current_org_id', true) IS NULL
                OR current_setting('app.current_org_id', true) = ''
                OR organization_id = current_setting('app.current_org_id', true)
            );
            """
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    for table in TENANT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{table} ON {table};")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY;")
