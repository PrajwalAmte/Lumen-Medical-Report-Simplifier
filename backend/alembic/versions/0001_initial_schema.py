"""Initial schema: jobs, results and the pgvector knowledge base.

Revision ID: 0001
Revises:
Create Date: 2026-10-25 00:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

EMBEDDING_DIMENSIONS = 512


def upgrade() -> None:
    op.create_table(
        "jobs",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("file_path", sa.String(), nullable=False),
        sa.Column("locale", sa.String(), server_default="en-IN"),
        sa.Column("context", sa.String(), server_default="auto"),
        sa.Column("status", sa.String(), server_default="queued"),
        sa.Column("stage", sa.String(), server_default="uploading"),
        sa.Column("progress", sa.Integer(), server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_jobs_status_created_at", "jobs", ["status", "created_at"])

    op.create_table(
        "results",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "job_id",
            sa.String(),
            sa.ForeignKey("jobs.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "result_json",
            sa.JSON().with_variant(postgresql.JSONB, "postgresql"),
            nullable=False,
        ),
        sa.Column("confidence", sa.Float(), server_default="0.0"),
        sa.Column("processing_time", sa.Integer(), nullable=True),
        sa.Column("llm_provider", sa.String(), nullable=True),
        sa.Column("model", sa.String(), nullable=True),
        sa.Column("cached", sa.Boolean(), server_default="false"),
        sa.Column("created_at", sa.DateTime(timezone=True)),
    )

    # RAG knowledge base (see scripts/index_catalogs.py).  An IVFFlat index
    # needs data to build its clusters, so it is created after indexing; an
    # exact scan is fine for the catalog's ~2000 rows.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "medical_knowledge",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(EMBEDDING_DIMENSIONS), nullable=False),
        sa.Column("source", sa.String(50), nullable=False),
        sa.Column("entity_id", sa.String(100), nullable=True),
        sa.Column("chunk_type", sa.String(30), nullable=True),
        sa.Column("metadata", postgresql.JSONB, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_mk_source", "medical_knowledge", ["source"])
    op.create_index("ix_mk_entity_id", "medical_knowledge", ["entity_id"])


def downgrade() -> None:
    op.drop_table("medical_knowledge")
    op.execute("DROP EXTENSION IF EXISTS vector")
    op.drop_table("results")
    op.drop_table("jobs")
