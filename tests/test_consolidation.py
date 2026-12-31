import unittest
from decimal import Decimal
from pathlib import Path
from sqlalchemy.exc import IntegrityError
import test_app
from extensions import db
from models import Program
from enterprise_catalog import ProductProfile,ProductOffer,amount
from quotations import _quote_recipient
from unittest.mock import patch

class ConsolidationTests(unittest.TestCase):
    setUp=test_app.AppTests.setUp
    tearDown=test_app.AppTests.tearDown
    csrf_token=test_app.AppTests.csrf_token

    def test_empty_alias_cannot_recommend_unrelated_product(self):
        from assistant_engine import Conversation
        with self.app.test_request_context("/"):
            talk=Conversation()
            for product in talk.products:product["keywords"]=[""]
            self.assertEqual(talk.match_products(talk.needs("pregunta desconocida")),[])

    def test_price_requires_currency_in_database(self):
        with self.app.app_context():
            p=Program(uuid="fixture",slug="fixture",name="Fixture",short_description="Prueba",description="Prueba")
            db.session.add(p);db.session.flush()
            db.session.add(ProductProfile(product_id=p.id,price=Decimal("1"),currency=None))
            with self.assertRaises(IntegrityError):db.session.commit()
            db.session.rollback()

    def test_price_validation_rejects_invalid_amounts(self):
        for value,currency in [("NaN","USD"),("-1","USD"),("1.001","USD"),("1","")]:
            with self.assertRaises(ValueError):amount(value,currency)
        self.assertEqual(amount("",""),(None,None))

    def test_default_commercial_recipient(self):
        with patch.dict("os.environ",{},clear=True):
            self.assertEqual(_quote_recipient("Software"),"cotizaciones@afcybersolutions.com.do")

    def test_startup_migrates_before_serving(self):
        # Render publica al fusionar: si la migración falla, la versión anterior sigue en línea.
        root=Path(__file__).resolve().parents[1]
        for name in ["Procfile","render.yaml"]:
            self.assertIn("flask db upgrade && gunicorn app:app",(root/name).read_text(encoding="utf-8"))

    def test_deferred_application_initialization_is_thread_safe(self):
        import app as module
        from concurrent.futures import ThreadPoolExecutor
        with patch.object(module,"should_auto_create_db",return_value=False),patch.object(module,"should_validate_db_on_startup",return_value=False),patch("sqlalchemy.engine.Engine.connect",side_effect=AssertionError("No database connection during factory/health")):
            def probe(_):
                application=module.create_app()
                return application.test_client().get("/health").status_code
            with ThreadPoolExecutor(max_workers=6) as pool:
                self.assertEqual(list(pool.map(probe,range(6))),[200]*6)

    def test_managed_catalog_import_is_idempotent_and_hidden_product_stays_hidden(self):
        import test_app
        import assistant
        test_app.AppTests.login(self)
        token=test_app.AppTests.csrf_token(self,"/admin/enterprise/productos")
        for _ in range(2):
            self.assertEqual(self.client.post("/admin/enterprise/catalogo/importar",data={"_csrf_token":token,"confirm":"on"}).status_code,302)
        with self.app.app_context():
            self.assertEqual(Program.query.count(),3)
        self.assertEqual(self.client.get("/suite/prestamos-enterprise").status_code,200)
        with self.app.app_context():
            item=Program.query.filter_by(slug="prestamos-enterprise").one();item.status="borrador";db.session.commit()
        self.assertEqual(self.client.get("/suite/prestamos-enterprise").status_code,404)
        with self.app.test_request_context("/"):
            self.assertNotIn("prestamos-enterprise",[p["id"] for p in assistant.products()])

    def test_internal_product_is_not_public(self):
        import assistant
        with self.app.app_context():
            item=Program(uuid="private-fixture",slug="private-fixture",name="Internal fixture",short_description="Fixture",description="Fixture",status="publicado",is_active=True)
            db.session.add(item);db.session.flush();db.session.add(ProductProfile(product_id=item.id,is_internal=True));db.session.commit()
        self.assertEqual(self.client.get("/suite/private-fixture").status_code,404)
        with self.app.test_request_context("/"):
            self.assertNotIn("programa-private-fixture",[p["id"] for p in assistant.products()])

    def test_contact_outbox_preserves_destination_without_request_context(self):
        import os,uuid
        from models import QuoteMail,EmailDelivery
        from quotations import create_quote,deliver_mail
        calls=[]
        with self.app.app_context(),patch.dict(os.environ,{"CONTACT_RECIPIENT":"info@afcybersolutions.com.do"}):
            quote,_=create_quote(dict(name="Fixture",phone="0000000000",email="fixture@example.com",requested_service="Software",description="Fixture"),"contact-qa-fixture",request_type="contacto")
            self.assertEqual(quote.request_type,"contacto")
            job=QuoteMail.query.filter_by(quote_id=quote.id,kind="administrador").one()
            def sender(recipient,subject,body,kind,**kwargs):
                calls.append(recipient)
                delivery=EmailDelivery(uuid=str(uuid.uuid4()),recipient=recipient,subject=subject,email_type=kind,status="enviado",provider="smtp")
                db.session.add(delivery);db.session.flush();return delivery
            self.assertTrue(deliver_mail(job.id,sender))
            self.assertEqual(calls,["info@afcybersolutions.com.do"])
