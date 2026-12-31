"""Validate and strengthen optional commercial prices without deleting data."""
from alembic import op
import sqlalchemy as sa
revision="20261209_0009"
down_revision="20261130_0008"
branch_labels=None
depends_on=None

def upgrade():
    connection=op.get_bind()
    for table,constraint in [("enterprise_product_profile","ck_enterprise_product_price"),("enterprise_product_offer","ck_enterprise_offer_price")]:
        invalid=connection.execute(sa.text("SELECT count(*) FROM "+table+" WHERE price IS NOT NULL AND (price<0 OR price>9999999999.99 OR currency IS NULL OR currency NOT IN ('DOP','USD','EUR'))")).scalar_one()
        if invalid:raise RuntimeError("Hay precios existentes que requieren revision comercial antes de migrar.")
    columns={column["name"]:column for column in sa.inspect(connection).get_columns("quote_request")}
    if "request_type" not in columns:
        op.add_column("quote_request",sa.Column("request_type",sa.String(20),nullable=False,server_default="legacy"))
    else:
        column=columns["request_type"]
        if not isinstance(column["type"],sa.String) or column["type"].length!=20 or column["nullable"]:
            raise RuntimeError("La columna request_type existente no coincide con el esquema esperado.")
    for table,constraint in [("enterprise_product_profile","ck_enterprise_product_price"),("enterprise_product_offer","ck_enterprise_offer_price")]:
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(constraint,type_="check")
            batch.create_check_constraint(constraint,"price IS NULL OR (price>=0 AND price<=9999999999.99 AND currency IS NOT NULL AND currency IN ('DOP','USD','EUR'))")

def downgrade():
    raise RuntimeError("No se debilitan restricciones automaticamente; restaure una copia verificada.")
