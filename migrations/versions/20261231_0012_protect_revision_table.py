"""Cierra la tabla de control de migraciones a las claves públicas de la API."""
from alembic import op

revision = "20261231_0012"
down_revision = "20261230_0011"
branch_labels = None
depends_on = None


def upgrade():
    # Flask entra como propietario y conserva el acceso; sin políticas, los demás roles no ven ni cambian filas.
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE alembic_version ENABLE ROW LEVEL SECURITY")


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE alembic_version DISABLE ROW LEVEL SECURITY")
