"""Administrative RBAC, append-only audit and RLS for backend-only application tables."""
from alembic import op
import sqlalchemy as sa
import json
revision="20261130_0007"
down_revision="20261130_0006"
branch_labels=None
depends_on=None
ROLE_DEFINITIONS={'owner': ('Propietario', ['*']), 'editor': ('Editor de contenidos', ['dashboard.read', 'catalog.write', 'content.write', 'documents.write', 'downloads.write', 'legal.write']), 'sales': ('Comercial', ['dashboard.read', 'leads.read', 'quotes.write', 'customers.read']), 'support': ('Soporte', ['dashboard.read', 'support.write', 'customers.read', 'documents.read'])}


def upgrade():
    bind=op.get_bind();inspector=sa.inspect(bind)
    if not inspector.has_table("enterprise_role"):
        op.create_table("enterprise_role",sa.Column("slug",sa.String(40),primary_key=True),sa.Column("label",sa.String(80),nullable=False),sa.Column("permissions",sa.Text(),nullable=False))
    if not inspector.has_table("enterprise_user_role"):
        op.create_table("enterprise_user_role",sa.Column("user_id",sa.Integer(),sa.ForeignKey("user.id"),primary_key=True),sa.Column("role_slug",sa.String(40),sa.ForeignKey("enterprise_role.slug"),primary_key=True),sa.Column("active",sa.Boolean(),nullable=False))
        op.create_index("ix_enterprise_user_role_role_active","enterprise_user_role",["role_slug","active"])
    for name,required in [("enterprise_role",{"slug","label","permissions"}),("enterprise_user_role",{"user_id","role_slug","active"})]:
        if not required.issubset({c["name"] for c in sa.inspect(bind).get_columns(name)}):
            raise RuntimeError("Esquema de permisos parcial. Revisar antes de continuar.")
    role=sa.table("enterprise_role",sa.column("slug",sa.String()),sa.column("label",sa.String()),sa.column("permissions",sa.Text()))
    grants=sa.table("enterprise_user_role",sa.column("user_id",sa.Integer()),sa.column("role_slug",sa.String()),sa.column("active",sa.Boolean()))
    users=sa.table("user",sa.column("id",sa.Integer()),sa.column("is_active_admin",sa.Boolean()))
    for slug,(label,permissions) in ROLE_DEFINITIONS.items():
        if bind.execute(sa.select(role.c.slug).where(role.c.slug==slug)).first() is None:
            bind.execute(role.insert().values(slug=slug,label=label,permissions=json.dumps(permissions)))
    # Preserve the capabilities of existing active admins; never create accounts or passwords.
    for (identifier,) in bind.execute(sa.select(users.c.id).where(users.c.is_active_admin.is_(True))).all():
        if bind.execute(sa.select(grants.c.user_id).where(grants.c.user_id==identifier,grants.c.role_slug=="owner")).first() is None:
            bind.execute(grants.insert().values(user_id=identifier,role_slug="owner",active=True))
    if bind.dialect.name=="postgresql":
        # No client Data API is used: table owners serve authorized requests through Flask.
        tables=('about_section', 'admin_audit_event', 'android_app_version', 'attachment', 'ceo_profile', 'contact_message', 'customer', 'document_template', 'document_version', 'download_event', 'electronic_signature', 'email_delivery', 'enterprise_legal_draft', 'enterprise_product_image', 'enterprise_product_manual', 'enterprise_role', 'enterprise_user_role', 'faq', 'hero_section', 'manual', 'plan', 'portfolio_project', 'program', 'public_rate_bucket', 'quote_mail', 'quote_request', 'service', 'service_document', 'service_request', 'signature_audit_event', 'signature_request', 'site_settings', 'social_link', 'testimonial', 'user')
        preparer=bind.dialect.identifier_preparer
        for name in tables:
            if sa.inspect(bind).has_table(name):
                op.execute(sa.text("ALTER TABLE "+preparer.quote(name)+" ENABLE ROW LEVEL SECURITY"))
        if bind.execute(sa.text("SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.proname='afcyber_guard_admin_audit'")).first() is None:
            op.execute(sa.text("CREATE FUNCTION public.afcyber_guard_admin_audit() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Audit records are append only' USING ERRCODE='42501'; END; $$"))
        if bind.execute(sa.text("SELECT 1 FROM pg_trigger WHERE tgname='enterprise_audit_immutable' AND tgrelid='admin_audit_event'::regclass")).first() is None:
            op.execute(sa.text("CREATE TRIGGER enterprise_audit_immutable BEFORE UPDATE OR DELETE ON admin_audit_event FOR EACH ROW EXECUTE FUNCTION public.afcyber_guard_admin_audit()"))


def downgrade():
    raise RuntimeError("No se eliminan permisos, RLS ni historial de auditoría automáticamente. Recuperación requiere procedimiento aprobado.")
