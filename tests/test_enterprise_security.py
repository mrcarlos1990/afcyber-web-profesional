import json
import re
import unittest
from unittest.mock import patch
from sqlalchemy.exc import OperationalError
import test_app
import app as module
from extensions import db
from models import User,AdminAuditEvent,ContactMessage
from enterprise_security import EnterpriseUserRole


class EnterpriseSecurityTests(unittest.TestCase):
    setUp=test_app.AppTests.setUp
    tearDown=test_app.AppTests.tearDown
    login=test_app.AppTests.login
    csrf_token=test_app.AppTests.csrf_token

    def role_client(self,role):
        with self.app.app_context():
            user=User(email=role+"@example.com",name="Cuenta ficticia "+role,is_active_admin=True)
            user.set_password("StrongAdmin123");db.session.add(user);db.session.flush()
            db.session.add(EnterpriseUserRole(user_id=user.id,role_slug=role,active=True));db.session.commit();identifier=user.id
        client=self.app.test_client();client.get("/admin/login")
        with client.session_transaction() as session:token=session["_csrf_token"]
        response=client.post("/admin/login",data={"_csrf_token":token,"email":role+"@example.com","password":"StrongAdmin123"})
        self.assertEqual(response.status_code,302)
        return client,identifier

    def test_editor_cannot_read_leads_change_users_or_access_audit(self):
        with self.app.app_context():
            db.session.add(ContactMessage(name="Contacto privado no visible",phone="0000000000",message="Fixture confidencial"));db.session.commit()
        client,identifier=self.role_client("editor")
        for route in ["/admin/users","/admin/messages","/admin/cotizaciones","/admin/documents","/admin/enterprise/roles","/admin/enterprise/auditoria"]:
            self.assertEqual(client.get(route).status_code,403,route)
        html=client.get("/admin").get_data(as_text=True)
        self.assertNotIn("Contacto privado no visible",html)
        self.assertNotIn('href="/admin/users"',html)
        self.assertEqual(client.get("/admin/enterprise/productos").status_code,200)

    def test_sales_cannot_publish_products_or_edit_legal(self):
        client,_=self.role_client("sales")
        self.assertEqual(client.get("/admin/cotizaciones").status_code,200)
        self.assertEqual(client.get("/admin/enterprise/productos").status_code,403)
        self.assertEqual(client.get("/admin/enterprise/legal").status_code,403)

    def test_owner_cannot_remove_last_owner_and_role_changes_require_confirmation(self):
        self.login();token=self.csrf_token("/admin/enterprise/roles")
        with self.app.app_context():owner=User.query.filter_by(email="admin@example.com").one().id
        payload={"_csrf_token":token,"user_id":owner,"roles":"editor"}
        self.assertEqual(self.client.post("/admin/enterprise/roles",data=payload).status_code,422)
        payload["confirm"]="on"
        self.assertEqual(self.client.post("/admin/enterprise/roles",data=payload).status_code,409)
        with self.app.app_context():self.assertTrue(db.session.get(EnterpriseUserRole,(owner,"owner")).active)

    def test_owner_can_assign_role_and_disabled_session_is_revoked(self):
        self.login();token=self.csrf_token("/admin/enterprise/roles")
        client,identifier=self.role_client("editor")
        payload={"_csrf_token":token,"user_id":identifier,"roles":"sales","confirm":"on"}
        self.assertEqual(self.client.post("/admin/enterprise/roles",data=payload).status_code,302)
        self.assertEqual(client.get("/admin/cotizaciones").status_code,200)
        self.assertEqual(client.get("/admin/enterprise/productos").status_code,403)
        with self.app.app_context():
            user=db.session.get(User,identifier);user.is_active_admin=False;db.session.commit()
        self.assertEqual(client.get("/admin").status_code,403)

    def test_csp_nonce_is_unique_and_does_not_allow_inline_or_eval_scripts(self):
        a=self.client.get("/");b=self.client.get("/")
        policy=a.headers["Content-Security-Policy"];script=policy.split("script-src ",1)[1].split(";",1)[0]
        self.assertNotIn("unsafe-inline",script);self.assertNotIn("unsafe-eval",script)
        nonce=re.search(r"'nonce-([^']+)'",script).group(1)
        self.assertIn('nonce="'+nonce+'"',a.get_data(as_text=True))
        self.assertNotEqual(policy,b.headers["Content-Security-Policy"])
        self.assertIn("frame-ancestors 'none'",policy)

    def test_login_limit_is_not_reset_by_new_browser_sessions(self):
        results=[]
        for _ in range(11):
            client=self.app.test_client();client.get("/admin/login")
            with client.session_transaction() as session:token=session["_csrf_token"]
            results.append(client.post("/admin/login",data={"_csrf_token":token,"email":"no-user@example.com","password":"invalid"},environ_overrides={"REMOTE_ADDR":"203.0.113.17"}).status_code)
        self.assertEqual(results[-1],429)
        self.assertTrue(all(v==200 for v in results[:-1]))

    def test_admin_audit_is_atomic_and_does_not_store_form_values(self):
        self.login();token=self.csrf_token("/admin/enterprise/productos")
        payload={"_csrf_token":token,"name":"Producto ficticio auditado","slug":"producto-auditado","short_description":"Descripción","description":"NO-COPIAR-ESTE-CONTENIDO-EN-LOGS","status":"borrador"}
        self.assertEqual(self.client.post("/admin/enterprise/productos",data=payload).status_code,302)
        with self.app.app_context():
            event=AdminAuditEvent.query.filter_by(item_type="program",action="enterprise_create").one()
            self.assertIsNotNone(event.item_id)
            self.assertNotIn(payload["description"],event.detail)
            self.assertEqual(json.loads(event.detail)["primary_key"]["id"],event.item_id)
            before=AdminAuditEvent.query.count()
        self.assertEqual(self.client.post("/admin/enterprise/productos",data=payload).status_code,422)
        with self.app.app_context():self.assertEqual(AdminAuditEvent.query.count(),before)

    def test_database_outage_returns_sanitized_503_without_template_queries(self):
        error=OperationalError("SELECT 1",{},Exception("internal fixture connection detail"))
        with patch.object(module,"get_settings",side_effect=error):response=self.client.get("/")
        self.assertEqual(response.status_code,503)
        self.assertNotIn("internal fixture",response.get_data(as_text=True))
        self.assertEqual(response.headers["Retry-After"],"30")
