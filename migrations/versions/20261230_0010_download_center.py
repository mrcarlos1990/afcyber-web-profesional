"""Versiones por plataforma, textos editables y copias duraderas. No borra ni reescribe datos."""
from alembic import op
import sqlalchemy as sa

revision = "20261230_0010"
down_revision = "20261209_0009"
branch_labels = None
depends_on = None

RELEASE_COLUMNS = [
    ("platform_code", sa.String(20), {}), ("architecture", sa.String(20), {}),
    ("status", sa.String(20), {"nullable": False, "server_default": "borrador"}),
    ("is_current", sa.Boolean(), {"nullable": False, "server_default": sa.false()}),
    ("provider", sa.String(20), {"nullable": False, "server_default": "local"}),
    ("original_name", sa.String(200), {}), ("mime_type", sa.String(100), {}), ("package_id", sa.String(255), {}),
    ("version_code", sa.BigInteger(), {}), ("min_os", sa.String(80), {}), ("signature_status", sa.String(20), {}),
    ("signature_detail", sa.String(300), {}), ("signer_sha256", sa.String(64), {}), ("signer_name", sa.String(300), {}),
    ("warnings", sa.Text(), {"nullable": False, "server_default": "[]"}),
    ("uploaded_by", sa.Integer(), {}), ("published_by", sa.Integer(), {}),
    ("published_at", sa.DateTime(), {}), ("retired_at", sa.DateTime(), {}),
]


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing = {c["name"] for c in inspector.get_columns("enterprise_product_release")}
    present = existing & {name for name, _, _ in RELEASE_COLUMNS}
    if present and len(present) != len(RELEASE_COLUMNS):
        raise RuntimeError("La tabla de versiones tiene un esquema parcial. Revisar antes de continuar.")
    if not present:
        with op.batch_alter_table("enterprise_product_release") as batch:
            for name, kind, options in RELEASE_COLUMNS:
                batch.add_column(sa.Column(name, kind, **options))
            batch.create_foreign_key("fk_enterprise_release_uploaded_by", "user", ["uploaded_by"], ["id"])
            batch.create_foreign_key("fk_enterprise_release_published_by", "user", ["published_by"], ["id"])
            batch.create_check_constraint("ck_enterprise_release_status", "status IN ('borrador','publicado','anterior','retirado')")
        op.execute("UPDATE enterprise_product_release SET status='publicado' WHERE published")
        op.create_index("uq_enterprise_release_current", "enterprise_product_release", ["product_id", "platform_code", "architecture"], unique=True,
            postgresql_where=sa.text("is_current"), sqlite_where=sa.text("is_current=1"))
        with op.batch_alter_table("enterprise_product_image") as batch:
            batch.drop_constraint("ck_enterprise_image_provider", type_="check")
            batch.create_check_constraint("ck_enterprise_image_provider", "provider IN ('local', 'supabase', 'static')")
    if "outcome" not in {c["name"] for c in inspector.get_columns("download_event")}:
        op.add_column("download_event", sa.Column("outcome", sa.String(20)))
    metadata = sa.MetaData()
    sa.Table("user", metadata, sa.Column("id", sa.Integer(), primary_key=True))
    tables = [
        sa.Table("enterprise_site_text", metadata, sa.Column("key", sa.String(80), primary_key=True), sa.Column("value", sa.Text(), nullable=False),
            sa.Column("updated_by", sa.Integer(), sa.ForeignKey("user.id")), sa.Column("updated_at", sa.DateTime(), nullable=False)),
        sa.Table("enterprise_stored_file", metadata, sa.Column("key", sa.String(255), primary_key=True), sa.Column("data", sa.LargeBinary(), nullable=False),
            sa.Column("sha256", sa.String(64), nullable=False), sa.Column("byte_size", sa.Integer(), nullable=False), sa.Column("created_at", sa.DateTime(), nullable=False)),
    ]
    for table in tables:
        if not inspector.has_table(table.name):
            table.create(bind)
        if bind.dialect.name == "postgresql":
            # Flask entra como propietario; las claves públicas de la API no deben leer estas tablas.
            op.execute(sa.text(f"ALTER TABLE {table.name} ENABLE ROW LEVEL SECURITY"))


def downgrade():
    raise RuntimeError("Las versiones, textos y archivos se conservan. Para volver atrás, restaure una copia verificada.")
