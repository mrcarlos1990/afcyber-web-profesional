"""Enterprise presentation checks against isolated fixtures; no live services."""
import unittest
from pathlib import Path
import test_app
from extensions import db
from models import Manual

class EnterpriseTests(unittest.TestCase):
    setUp = test_app.AppTests.setUp
    tearDown = test_app.AppTests.tearDown

    def test_enterprise_centers_render_and_preserve_forms(self):
        for path, title in [("/suite", "AFCyber Enterprise"), ("/documentacion", "Centro de documentación"), ("/legal", "Centro legal")]:
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                self.assertIn(title, response.get_data(as_text=True))
                self.assertIn("assistant-toggle", response.get_data(as_text=True))
        self.assertEqual(self.client.get("/cotizacion").status_code, 200)
        self.assertEqual(self.client.get("/admin").status_code, 302)

    def test_suite_uses_shared_catalog_and_escapes_query(self):
        html = self.client.get("/suite").get_data(as_text=True)
        self.assertIn("AFCyber Préstamos Enterprise", html)
        self.assertNotIn("License Manager", html)
        self.assertIn("no confirmado", html)
        filtered = self.client.get("/suite?q=préstamos").get_data(as_text=True)
        self.assertIn("AFCyber Préstamos Enterprise", filtered)
        self.assertNotIn("<h2>MultiNegocios</h2>", filtered)
        injected = self.client.get('/suite?q=<script>alert(1)</script>').get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", injected)

    def test_documentation_excludes_drafts_deleted_and_inactive(self):
        with self.app.app_context():
            for slug, status, active in [("publico", "publicado", True), ("privado", "borrador", True), ("oculto", "publicado", False)]:
                db.session.add(Manual(uuid=slug, slug=slug, title="Documento " + slug, description="Guía verificada", status=status, is_active=active, category="Guías"))
            db.session.commit()
        html = self.client.get("/documentacion").get_data(as_text=True)
        self.assertIn("Documento publico", html)
        self.assertNotIn("Documento privado", html)
        self.assertNotIn("Documento oculto", html)
        html = self.client.get("/documentacion?q=%25").get_data(as_text=True)
        self.assertNotIn("Documento publico", html)

    def test_documentation_paginates_and_filters(self):
        with self.app.app_context():
            for i in range(14):
                db.session.add(Manual(uuid=str(i), slug="guia-"+str(i), title="Guía " + str(i), description="Configuración", status="publicado", is_active=True, category="Guías"))
            db.session.commit()
        html = self.client.get("/documentacion").get_data(as_text=True)
        self.assertEqual(html.count("Consultar documento"), 12)
        self.assertIn("Siguiente", html)
        self.assertEqual(self.client.get("/documentacion?pagina=2").get_data(as_text=True).count("Consultar documento"), 2)
        self.assertNotIn("Consultar documento", self.client.get("/documentacion?categoria=Inexistente").get_data(as_text=True))

    def test_legal_center_only_links_existing_approved_documents(self):
        self.assertEqual(self.client.get("/legal").status_code, 200)
        for path in ["/privacy-policy", "/terms-and-conditions", "/politica-de-calidad"]:
            self.assertEqual(self.client.get(path).status_code, 200)
        self.assertNotIn("reembolsos", self.client.get("/legal").get_data(as_text=True).lower())

    def test_theme_navigation_and_sitemap(self):
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn("site.css", html)
        self.assertIn("enterprise.js", html)
        self.assertIn('href="/suite"', html)
        self.assertIn('class="btn btn-download nav-download" href="/descargas"', html)
        self.assertIn('aria-pressed="false"', html)
        sitemap = self.client.get("/sitemap.xml").get_data(as_text=True)
        for path in ["/suite", "/documentacion", "/legal"]:
            self.assertIn(path, sitemap)

    def test_quote_product_is_prefilled_and_escaped(self):
        html=self.client.get("/cotizacion?product=Producto+verificado").get_data(as_text=True)
        self.assertIn('value="Producto verificado"',html)
        self.assertNotIn('<script>alert(1)</script>',self.client.get('/cotizacion?product=<script>alert(1)</script>').get_data(as_text=True))

    def test_pdf_preview_checks_publication_and_integrity(self):
        import hashlib
        from pathlib import Path
        with self.app.app_context():
            path=Path(self.app.config["PRIVATE_STORAGE_ROOT"])/"manuals"/"preview.pdf"
            path.parent.mkdir(parents=True,exist_ok=True)
            content=b"%PDF-1.4\n%%EOF";path.write_bytes(content)
            manual=Manual(uuid="preview",slug="preview",title="Guía",description="Guía",status="publicado",is_active=True,file_path="manuals/preview.pdf",sha256=hashlib.sha256(content).hexdigest())
            db.session.add(manual);db.session.commit()
        response=self.client.get("/documentacion/ver/preview")
        self.assertEqual(response.status_code,200);self.assertIn("inline",response.headers["Content-Disposition"]);self.assertIn("sandbox",response.headers["Content-Security-Policy"]);response.close()
        with self.app.app_context():
            manual=Manual.query.filter_by(slug="preview").one();manual.status="borrador";db.session.commit()
        self.assertEqual(self.client.get("/documentacion/ver/preview").status_code,404)

    def test_extreme_filter_numbers_do_not_overflow_database_parameters(self):
        self.assertEqual(self.client.get("/documentacion?producto="+"9"*100).status_code,400)
        self.assertEqual(self.client.get("/documentacion?pagina="+"9"*100).status_code,200)
