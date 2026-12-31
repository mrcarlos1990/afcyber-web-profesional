import importlib.util
import unittest
from pathlib import Path
from sqlalchemy import create_engine, text
from sqlalchemy.schema import CreateTable
from sqlalchemy.dialects import postgresql
from alembic.migration import MigrationContext
from alembic.operations import Operations
import test_app
from extensions import db
from enterprise_content import LegalDraft, ProductManual
from enterprise_media import ProductImage
from models import Manual, Program


class ContentTests(unittest.TestCase):
    setUp=test_app.AppTests.setUp
    tearDown=test_app.AppTests.tearDown
    login=test_app.AppTests.login
    csrf_token=test_app.AppTests.csrf_token

    def test_legal_drafts_preserve_versions_escape_html_and_cannot_publish(self):
        path="/admin/enterprise/legal"
        self.assertEqual(self.client.get(path).status_code,302)
        self.login();token=self.csrf_token(path)
        payload={"_csrf_token":token,"title":"EULA de prueba","slug":"eula-prueba","content":"<script>alert(1)</script>","status":"borrador"}
        self.assertEqual(self.client.post(path,data=payload).status_code,302)
        payload["content"]="Nueva redacción de prueba";self.assertEqual(self.client.post(path,data=payload).status_code,302)
        html=self.client.get(path).get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>",html);self.assertIn("&lt;script&gt;",html)
        with self.app.app_context():
            self.assertEqual([r.version for r in LegalDraft.query.order_by(LegalDraft.id)],[1,2])
        self.assertNotIn("EULA de prueba",self.client.get("/legal").get_data(as_text=True))
        payload["status"]="publicado";self.assertEqual(self.client.post(path,data=payload).status_code,422)
        with self.app.app_context():self.assertEqual(LegalDraft.query.count(),2)

    def test_multiple_manuals_use_existing_records_and_relationship_is_idempotent(self):
        with self.app.app_context():
            product=Program(uuid="p1",slug="p1",name="Producto documental",short_description="Descripción",description="Descripción",status="publicado",is_active=True)
            db.session.add(product);db.session.flush();pid=product.id
            ids=[]
            for i in range(2):
                m=Manual(uuid=str(i),slug="manual-"+str(i),title="Guía publicada "+str(i),description="Contenido",status="publicado",is_active=True)
                db.session.add(m);db.session.flush();ids.append(m.id)
            db.session.commit()
        path="/admin/enterprise/documentacion";self.login();token=self.csrf_token(path)
        for mid in ids+[ids[0]]:
            self.assertEqual(self.client.post(path,data={"_csrf_token":token,"product_id":pid,"manual_id":mid}).status_code,302)
        with self.app.app_context():self.assertEqual(ProductManual.query.count(),2)
        html=self.client.get("/documentacion?producto="+str(pid)).get_data(as_text=True)
        self.assertIn("Guía publicada 0",html);self.assertIn("Guía publicada 1",html)


class MigrationTests(unittest.TestCase):
    def test_additive_migrations_preserve_existing_rows_and_refuse_downgrade(self):
        engine=create_engine("sqlite:///:memory:")
        modules=[]
        for filename in ["20261130_0004_enterprise_gallery.py","20261130_0005_enterprise_content.py"]:
            p=Path(__file__).resolve().parents[1]/"migrations/versions"/filename
            spec=importlib.util.spec_from_file_location(filename.replace(".","_"),p)
            module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);modules.append(module)
        with engine.begin() as connection:
            for name in ["program","manual","user"]:
                connection.execute(text('CREATE TABLE "'+name+'" (id INTEGER PRIMARY KEY)'))
                connection.execute(text('INSERT INTO "'+name+'" (id) VALUES (1)'))
            operations=Operations(MigrationContext.configure(connection))
            for module in modules:
                module.op=operations;module.upgrade();module.upgrade()
                with self.assertRaises(RuntimeError):module.downgrade()
            for name in ["program","manual","user"]:
                self.assertEqual(connection.execute(text('SELECT COUNT(*) FROM "'+name+'"')).scalar(),1)
        for model in [ProductImage,ProductManual,LegalDraft]:
            ddl=str(CreateTable(model.__table__).compile(dialect=postgresql.dialect()))
            self.assertIn("CREATE TABLE",ddl);self.assertNotIn("DROP",ddl)
