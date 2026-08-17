"""indexes for hot query paths

Foreign-key columns don't get an automatic index in Postgres (unlike some
other DBs) — these four are the ones the app actually filters/sorts on
repeatedly (see build-spec.md §5.6): documents.kb_id, messages.conversation_id
(+ created_at for the history ORDER BY), conversations.(org_id, user_id) (+
updated_at for the list ORDER BY), and org_members.user_id (the org_id+user_id
UNIQUE constraint already indexes user_id-with-org_id, but not a user_id-only
lookup, which orgs.py's "list my orgs" and auth.py's provisioning backfill
both do). Tables are tiny today so this isn't fixing a current slowdown — it's
heading off the sequential-scan cliff before messages/documents grow enough
to hit it.

Revision ID: 0003
Revises: 0002
Create Date: 2026-08-17

"""
from typing import Sequence, Union

from alembic import op

revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index("ix_documents_kb_id", "documents", ["kb_id"])
    op.create_index("ix_messages_conversation_id_created_at", "messages", ["conversation_id", "created_at"])
    op.create_index("ix_conversations_org_id_user_id_updated_at", "conversations", ["org_id", "user_id", "updated_at"])
    op.create_index("ix_org_members_user_id", "org_members", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_org_members_user_id", table_name="org_members")
    op.drop_index("ix_conversations_org_id_user_id_updated_at", table_name="conversations")
    op.drop_index("ix_messages_conversation_id_created_at", table_name="messages")
    op.drop_index("ix_documents_kb_id", table_name="documents")
