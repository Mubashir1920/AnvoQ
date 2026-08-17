"""provisioned tenancy + session auth

Revision ID: 0002
Revises: 0001
Create Date: 2026-08-13

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Dev-only data: self-serve signup test rows are being retired in favor of
    # CLI/OTP provisioning. Wiping avoids carrying legacy bcrypt hashes and
    # stale 'owner' role values forward — confirmed acceptable, no production
    # data exists yet.
    op.execute(
        "TRUNCATE organizations, users, org_members, knowledge_bases, documents, "
        "conversations, messages, query_logs RESTART IDENTITY CASCADE"
    )

    op.add_column("users", sa.Column("must_reset_password", sa.Boolean(), nullable=False, server_default=sa.text("true")))
    op.add_column("users", sa.Column("password_reset_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.add_column("users", sa.Column("invited_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True))

    op.add_column("org_members", sa.Column("invited_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.add_column("org_members", sa.Column("joined_at", sa.TIMESTAMP(timezone=True), nullable=True))
    op.drop_constraint("org_members_role_check", "org_members", type_="check")
    op.create_check_constraint("org_members_role_check", "org_members", "role IN ('org_admin','member')")

    op.create_table(
        "platform_admins",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False, unique=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
    )

    op.create_table(
        "provisioning_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("target_org_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("target_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("metadata", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
    )

    op.create_table(
        "sessions",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.TIMESTAMP(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("expires_at", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("sessions")
    op.drop_table("provisioning_events")
    op.drop_table("platform_admins")

    op.drop_constraint("org_members_role_check", "org_members", type_="check")
    op.create_check_constraint("org_members_role_check", "org_members", "role IN ('owner','admin','member')")
    op.drop_column("org_members", "joined_at")
    op.drop_column("org_members", "invited_at")

    op.drop_column("users", "invited_by")
    op.drop_column("users", "password_reset_at")
    op.drop_column("users", "must_reset_password")
