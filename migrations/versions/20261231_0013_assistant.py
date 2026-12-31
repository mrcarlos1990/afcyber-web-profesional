"""Conocimiento por función, índice de manuales y seguimiento de solicitudes. No modifica datos existentes."""
from alembic import op
import sqlalchemy as sa

revision = "20261231_0013"
down_revision = "20261231_0012"
branch_labels = None
depends_on = None

NAMES = ["enterprise_knowledge", "enterprise_manual_page", "enterprise_assistant_question", "enterprise_case", "enterprise_case_note"]


def text(name, size=None):
    return sa.Column(name, sa.String(size) if size else sa.Text(), nullable=False, server_default="")


def tables():
    meta = sa.MetaData()
    for name in ("program", "manual", "user", "quote_request", "service_request"):
        sa.Table(name, meta, sa.Column("id", sa.Integer(), primary_key=True))
    link = lambda name, target, **options: sa.Column(name, sa.Integer(), sa.ForeignKey(target + ".id"), **options)
    sa.Table("enterprise_knowledge", meta, sa.Column("id", sa.Integer(), primary_key=True), link("product_id", "program", nullable=False, index=True),
        sa.Column("module", sa.String(120), nullable=False), sa.Column("name", sa.String(160), nullable=False), text("platform", 20), text("version", 60), text("synonyms"), text("summary"),
        text("requirements"), text("permissions"), text("steps"), text("result"), text("example"), text("troubles"), link("manual_id", "manual", index=True), sa.Column("source_page", sa.Integer()),
        text("source_section", 160), text("source_print", 64), sa.Column("status", sa.String(20), nullable=False, server_default="pendiente"), sa.Column("published", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"), sa.Column("reviewed_on", sa.Date()), link("updated_by", "user"), sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("product_id", "platform", "version", "name", name="uq_enterprise_knowledge_function"),
        sa.CheckConstraint("status IN ('verificada','faltan_pasos','pendiente')", name="ck_enterprise_knowledge_status"))
    sa.Table("enterprise_manual_page", meta, link("manual_id", "manual", primary_key=True), sa.Column("page", sa.Integer(), primary_key=True), sa.Column("manual_sha256", sa.String(64), nullable=False),
        sa.Column("text", sa.Text(), nullable=False), sa.Column("fingerprint", sa.String(64), nullable=False), sa.Column("status", sa.String(20), nullable=False),
        sa.CheckConstraint("status IN ('ok','revisar','aprobada')", name="ck_enterprise_manual_page_status"))
    sa.Table("enterprise_assistant_question", meta, sa.Column("id", sa.Integer(), primary_key=True), sa.Column("text_key", sa.String(64), nullable=False, unique=True), sa.Column("text", sa.String(160), nullable=False),
        link("product_id", "program"), sa.Column("times", sa.Integer(), nullable=False), sa.Column("resolved", sa.Boolean(), nullable=False, server_default=sa.false()), sa.Column("last_at", sa.DateTime(), nullable=False, index=True))
    sa.Table("enterprise_case", meta, sa.Column("id", sa.Integer(), primary_key=True), link("quote_id", "quote_request", unique=True), link("service_request_id", "service_request", unique=True),
        sa.Column("kind", sa.String(20), nullable=False), sa.Column("channel", sa.String(20), nullable=False), link("product_id", "program", index=True), sa.Column("platform", sa.String(20), nullable=False),
        link("assignee_id", "user", index=True), sa.Column("next_follow_up", sa.Date(), index=True), sa.Column("closed_at", sa.DateTime()), sa.Column("submission_key", sa.String(64), unique=True),
        sa.Column("mail_status", sa.String(20), nullable=False), sa.Column("mail_attempts", sa.Integer(), nullable=False), sa.Column("created_at", sa.DateTime(), nullable=False), sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("(quote_id IS NULL) <> (service_request_id IS NULL)", name="ck_enterprise_case_one_request"))
    sa.Table("enterprise_case_note", meta, sa.Column("id", sa.Integer(), primary_key=True), link("case_id", "enterprise_case", nullable=False, index=True), link("user_id", "user"),
        sa.Column("text", sa.Text(), nullable=False), sa.Column("created_at", sa.DateTime(), nullable=False))
    return meta


def upgrade():
    bind = op.get_bind()
    inspector, meta = sa.inspect(bind), tables()
    for name in NAMES:
        if not inspector.has_table(name):
            meta.tables[name].create(bind)
        if bind.dialect.name == "postgresql":
            # Flask entra como propietario; las claves públicas de la API no leen estas tablas.
            op.execute(sa.text(f"ALTER TABLE {name} ENABLE ROW LEVEL SECURITY"))
    from knowledge_seed import load
    load(bind)


def downgrade():
    """Las solicitudes y sus clientes no se tocan. Solo se retira lo que creó esta versión, y nunca notas o fichas propias."""
    bind = op.get_bind()
    used = bind.execute(sa.text("SELECT (SELECT count(*) FROM enterprise_case_note) + (SELECT count(*) FROM enterprise_case) + (SELECT count(*) FROM enterprise_knowledge WHERE updated_by IS NOT NULL)")).scalar()
    if used:
        raise RuntimeError("Hay seguimientos, notas o fichas editadas. Respalda esas tablas antes de retirarlas; para volver al código anterior no hace falta borrarlas.")
    for name in reversed(NAMES):
        op.drop_table(name)
