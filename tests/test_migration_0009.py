"""Actual SQLite migration execution with legacy data; no application/global DB."""
import importlib.util
from pathlib import Path
import unittest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations

class Migration0009Tests(unittest.TestCase):
    def setUp(self):
        self.engine=sa.create_engine("sqlite://")
        self.connection=self.engine.connect()
        metadata=sa.MetaData()
        for table,name in [("enterprise_product_profile","ck_enterprise_product_price"),("enterprise_product_offer","ck_enterprise_offer_price")]:
            sa.Table(table,metadata,sa.Column("id",sa.Integer,primary_key=True),sa.Column("price",sa.Numeric(12,2)),sa.Column("currency",sa.String(3)),sa.CheckConstraint("price IS NULL OR (price>=0 AND currency IN ('DOP','USD','EUR'))",name=name))
        sa.Table("quote_request",metadata,sa.Column("id",sa.Integer,primary_key=True))
        metadata.create_all(self.connection)
        self.connection.execute(sa.text("INSERT INTO quote_request(id) VALUES (1)"));self.connection.commit()
        path=Path(__file__).resolve().parents[1]/"migrations/versions/20261209_0009_price_currency.py"
        spec=importlib.util.spec_from_file_location("migration9",path);self.module=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.module)
    def tearDown(self):self.connection.close();self.engine.dispose()
    def upgrade(self):
        with Operations.context(MigrationContext.configure(self.connection)):self.module.upgrade()
    def test_legacy_row_is_preserved_and_tagged_without_guessing_origin(self):
        self.upgrade()
        self.assertEqual(self.connection.execute(sa.text("SELECT request_type FROM quote_request WHERE id=1")).scalar_one(),"legacy")
    def test_invalid_price_blocks_before_any_schema_change(self):
        self.connection.execute(sa.text("INSERT INTO enterprise_product_offer(id,price,currency) VALUES (1,1,NULL)"));self.connection.commit()
        with self.assertRaises(RuntimeError):self.upgrade()
        self.assertNotIn("request_type",[c["name"] for c in sa.inspect(self.connection).get_columns("quote_request")])
    def test_current_baseline_column_is_accepted_without_duplicate_add(self):
        self.connection.execute(sa.text("ALTER TABLE quote_request ADD COLUMN request_type VARCHAR(20) NOT NULL DEFAULT 'legacy'"));self.connection.commit();self.upgrade()
        self.assertEqual(self.connection.execute(sa.text("SELECT count(*) FROM quote_request")).scalar_one(),1)
    def test_downgrade_cannot_remove_history(self):
        with self.assertRaises(RuntimeError):self.module.downgrade()
        self.assertEqual(self.connection.execute(sa.text("SELECT count(*) FROM quote_request")).scalar_one(),1)
