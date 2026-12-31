"""Add persistent Enterprise gallery metadata without altering existing tables."""
from alembic import op
import sqlalchemy as sa
revision = "20261130_0004"
down_revision = "20261025_0003"
branch_labels = None
depends_on = None


def upgrade():
    # Baseline creates current metadata on an empty database; normal upgrades create this table.
    inspector = sa.inspect(op.get_bind())
    if inspector.has_table("enterprise_product_image"):
        required = {"id", "product_id", "provider", "object_key", "sha256", "byte_size", "width", "height", "title", "description", "alt", "position", "visible", "is_cover", "uploaded_by", "created_at"}
        if not required.issubset({c["name"] for c in inspector.get_columns("enterprise_product_image")}):
            raise RuntimeError("Existe una tabla de galería parcial. Revisar el esquema antes de continuar.")
        return
    op.create_table("enterprise_product_image",
        sa.Column("id",sa.String(32),primary_key=True),
        sa.Column("product_id",sa.Integer(),sa.ForeignKey("program.id"),nullable=False),
        sa.Column("provider",sa.String(20),nullable=False),
        sa.Column("object_key",sa.String(255),nullable=False,unique=True),
        sa.Column("sha256",sa.String(64),nullable=False),
        sa.Column("byte_size",sa.Integer(),nullable=False),
        sa.Column("width",sa.Integer(),nullable=False),sa.Column("height",sa.Integer(),nullable=False),
        sa.Column("title",sa.String(180),nullable=False),sa.Column("description",sa.String(1000),nullable=False),
        sa.Column("alt",sa.String(300),nullable=False),sa.Column("position",sa.Integer(),nullable=False),
        sa.Column("visible",sa.Boolean(),nullable=False),sa.Column("is_cover",sa.Boolean(),nullable=False),
        sa.Column("uploaded_by",sa.Integer(),sa.ForeignKey("user.id"),nullable=False),
        sa.Column("created_at",sa.DateTime(),nullable=False),
        sa.CheckConstraint("provider IN ('local', 'supabase')",name="ck_enterprise_image_provider"))
    op.create_index("ix_enterprise_product_image_product_id","enterprise_product_image",["product_id"])


def downgrade():
    raise RuntimeError("La recuperación conserva las capturas y sus metadatos. No se eliminan tablas automáticamente.")
