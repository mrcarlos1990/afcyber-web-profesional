"""Managed commercial profiles, software releases and offers; persistent bucket references."""
from alembic import op
import sqlalchemy as sa
revision="20261130_0008"
down_revision="20261130_0007"
branch_labels=None
depends_on=None


def upgrade():
    bind=op.get_bind();metadata=sa.MetaData()
    sa.Table("program",metadata,sa.Column("id",sa.Integer(),primary_key=True))
    tables=[]
    tables.append(sa.Table('enterprise_product_profile',metadata,
        sa.Column('product_id', sa.Integer, sa.ForeignKey('program.id'), primary_key=True),
        sa.Column('legacy_id', sa.String(180), unique=True),
        sa.Column('commercial_status', sa.String(20), nullable=False),
        sa.Column('features', sa.Text, nullable=False),
        sa.Column('benefits', sa.Text, nullable=False),
        sa.Column('keywords', sa.Text, nullable=False),
        sa.Column('faqs', sa.Text, nullable=False),
        sa.Column('video_url', sa.String(500)),
        sa.Column('seo_title', sa.String(180)),
        sa.Column('seo_description', sa.String(320)),
        sa.Column('price', sa.Numeric(12, 2)),
        sa.Column('currency', sa.String(3)),
        sa.Column('demo_available', sa.Boolean, nullable=False),
        sa.Column('is_internal', sa.Boolean, nullable=False),
        sa.CheckConstraint("commercial_status IN ('DISPONIBLE','EN_DESARROLLO','PROXIMAMENTE','NO_CONFIRMADO')", name='ck_enterprise_product_status'),
        sa.CheckConstraint("price IS NULL OR (price>=0 AND currency IN ('DOP','USD','EUR'))", name='ck_enterprise_product_price')))
    tables.append(sa.Table('enterprise_product_release',metadata,
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('product_id', sa.Integer, sa.ForeignKey('program.id'), nullable=False),
        sa.Column('version', sa.String(60), nullable=False),
        sa.Column('platform', sa.String(120), nullable=False),
        sa.Column('release_notes', sa.Text, nullable=False),
        sa.Column('published_on', sa.Date),
        sa.Column('published', sa.Boolean, nullable=False),
        sa.Column('file_path', sa.String(255)),
        sa.Column('sha256', sa.String(64)),
        sa.Column('file_size', sa.Integer, nullable=False),
        sa.Column('created_at', sa.DateTime, nullable=False),
        sa.UniqueConstraint('product_id', 'version', 'platform', name='uq_enterprise_release_identity')))
    tables.append(sa.Table('enterprise_product_offer',metadata,
        sa.Column('id', sa.Integer, primary_key=True),
        sa.Column('product_id', sa.Integer, sa.ForeignKey('program.id'), nullable=False),
        sa.Column('name', sa.String(120), nullable=False),
        sa.Column('description', sa.String(2000), nullable=False),
        sa.Column('price', sa.Numeric(12, 2)),
        sa.Column('currency', sa.String(3)),
        sa.Column('published', sa.Boolean, nullable=False),
        sa.UniqueConstraint('product_id', 'name', name='uq_enterprise_offer_name'),
        sa.CheckConstraint("price IS NULL OR (price>=0 AND currency IN ('DOP','USD','EUR'))", name='ck_enterprise_offer_price')))
    inspector=sa.inspect(bind)
    for table in tables:
        if not inspector.has_table(table.name):
            table.create(bind)
            if table.name in {"enterprise_product_release","enterprise_product_offer"}:
                op.create_index("ix_"+table.name+"_product_id",table.name,["product_id"])
        elif not set(table.c.keys()).issubset({c["name"] for c in sa.inspect(bind).get_columns(table.name)}):
            raise RuntimeError("Existe un esquema comercial parcial. Revisar antes de continuar.")
        if bind.dialect.name=="postgresql":
            op.execute(sa.text("ALTER TABLE "+bind.dialect.identifier_preparer.quote(table.name)+" ENABLE ROW LEVEL SECURITY"))
    if "bucket" not in {c["name"] for c in sa.inspect(bind).get_columns("enterprise_product_image")}:
        op.add_column("enterprise_product_image",sa.Column("bucket",sa.String(100),nullable=False,server_default="product-images"))


def downgrade():
    raise RuntimeError("Las fichas, planes, versiones y referencias de archivos se conservan. No se borran automáticamente.")
