"""Link existing manuals to products and preserve immutable legal drafts."""
from alembic import op
import sqlalchemy as sa
revision="20261130_0005"
down_revision="20261130_0004"
branch_labels=None
depends_on=None


def upgrade():
    inspector=sa.inspect(op.get_bind())
    if not inspector.has_table("enterprise_product_manual"):
        op.create_table("enterprise_product_manual",
            sa.Column("product_id",sa.Integer(),sa.ForeignKey("program.id"),primary_key=True),
            sa.Column("manual_id",sa.Integer(),sa.ForeignKey("manual.id"),primary_key=True),
            sa.Column("created_at",sa.DateTime(),nullable=False))
    elif not {"product_id","manual_id","created_at"}.issubset({c["name"] for c in inspector.get_columns("enterprise_product_manual")}):
        raise RuntimeError("Relaciones documentales parciales; revisar antes de continuar.")
    if not inspector.has_table("enterprise_legal_draft"):
        op.create_table("enterprise_legal_draft",
            sa.Column("id",sa.Integer(),primary_key=True),sa.Column("slug",sa.String(180),nullable=False),
            sa.Column("version",sa.Integer(),nullable=False),sa.Column("title",sa.String(180),nullable=False),
            sa.Column("content",sa.Text(),nullable=False),sa.Column("status",sa.String(30),nullable=False),
            sa.Column("edited_by",sa.Integer(),sa.ForeignKey("user.id"),nullable=False),sa.Column("created_at",sa.DateTime(),nullable=False),
            sa.UniqueConstraint("slug","version",name="uq_enterprise_legal_draft_version"),
            sa.CheckConstraint("status IN ('borrador', 'en_revision')",name="ck_enterprise_legal_draft_status"))
        op.create_index("ix_enterprise_legal_draft_slug","enterprise_legal_draft",["slug"])
    elif not {"id","slug","version","title","content","status","edited_by","created_at"}.issubset({c["name"] for c in inspector.get_columns("enterprise_legal_draft")}):
        raise RuntimeError("Borradores legales parciales; revisar antes de continuar.")


def downgrade():
    raise RuntimeError("Se conserva el historial legal y documental. No se eliminan tablas automáticamente.")
