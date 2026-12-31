"""La memoria de contenido acelera las visitas sin mostrar datos antiguos."""
import threading
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import event

import content_cache
import test_downloads
from extensions import db
from models import Program, SiteSettings


class CachedDownloadCentreTests(test_downloads.DownloadCentreTests):
    """Repite todo el centro de descargas con la memoria encendida y añade sus casos propios."""

    def setUp(self):
        previous = self.app_config().get("CONTENT_CACHE_SECONDS")
        self.addCleanup(self.app_config().__setitem__, "CONTENT_CACHE_SECONDS", previous)
        self.addCleanup(content_cache.clear)
        self.app_config()["CONTENT_CACHE_SECONDS"] = 600
        super().setUp()
        content_cache.clear()

    @staticmethod
    def app_config():
        return test_downloads.test_app.app_module.app.config

    def count(self, path, client=None):
        statements = []
        with self.app.app_context():
            engine = db.engine
        listener = lambda *args: statements.append(args[2])
        event.listen(engine, "before_cursor_execute", listener)
        try:
            response = (client or self.app.test_client()).get(path, headers=test_downloads.BROWSER)
        finally:
            event.remove(engine, "before_cursor_execute", listener)
        return response, len(statements)

    def test_second_visit_needs_no_queries_and_is_the_same_page(self):
        for path in ("/", "/descargas", "/suite", "/programas/programa-prueba", "/contacto"):
            with self.subTest(path=path):
                client = self.app.test_client()
                first, _ = self.count(path, client)
                second, queries = self.count(path, client)
                self.assertEqual((first.status_code, second.status_code, queries), (200, 200, 0))

    def test_admin_changes_are_visible_on_the_next_visit(self):
        self.assertNotIn("Texto recién guardado", self.visitor("/programas/programa-prueba").get_data(as_text=True))
        with self.app.app_context():
            db.session.get(Program, self.product).short_description = "Texto recién guardado"
            db.session.commit()
        self.assertIn("Texto recién guardado", self.visitor("/programas/programa-prueba").get_data(as_text=True))

    def test_bulk_update_also_clears(self):
        self.visitor("/descargas")
        with self.app.app_context():
            Program.query.filter_by(id=self.product).update({"name": "Nombre masivo"})
            db.session.commit()
        self.assertIn("Nombre masivo", self.visitor("/descargas").get_data(as_text=True))

    def test_cancelled_change_is_never_shown(self):
        with self.app.app_context():
            db.session.get(Program, self.product).name = "Cambio cancelado"
            db.session.flush()
            db.session.rollback()
        self.assertNotIn("Cambio cancelado", self.visitor("/descargas").get_data(as_text=True))

    def test_result_read_during_a_change_is_not_kept(self):
        original = content_cache._detached
        def change_meanwhile(state, frozen):
            content_cache.clear()
            return original(state, frozen)
        content_cache._detached = change_meanwhile
        try:
            self.visitor("/descargas")
        finally:
            content_cache._detached = original
        self.assertEqual(content_cache._entries, {})

    def test_personal_data_and_admin_are_never_kept(self):
        self.client.get("/admin/downloads")
        self.client.get("/admin/messages")
        self.assertEqual(content_cache._entries, {})
        self.visitor("/")
        self.visitor("/contacto")
        allowed = {m.__tablename__ for m in content_cache.content_models()}
        private = {"user", "contact_message", "quote_request", "customer", "download_event", "service_request", "service_document"}
        self.assertFalse(allowed & private)

    def test_simultaneous_visits(self):
        """Los objetos guardados se leen a la vez desde varios hilos sin compartir sesión."""
        with self.app.app_context():
            self.assertIsNotNone(SiteSettings.query.first())
        with self.app.test_request_context("/"):
            expected = Program.query.filter_by(id=self.product).one().name
        barrier = threading.Barrier(8)
        def visit(_):
            barrier.wait()
            names = set()
            for _ in range(40):
                with self.app.test_request_context("/"):
                    names.add(Program.query.filter_by(id=self.product).one().name)
            return names
        with ThreadPoolExecutor(8) as pool:
            self.assertEqual(set().union(*pool.map(visit, range(8))), {expected})

