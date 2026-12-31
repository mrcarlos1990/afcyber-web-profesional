"""Centro de descargas: validación, carga por fragmentos, publicación, retirada y estadísticas."""
import hashlib
import io
import json
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import test_app
from enterprise_catalog import ProductProfile, ProductRelease
from extensions import db
from models import DownloadEvent, Program
from package_inspection import PackageError, inspect_package, is_forbidden_name
from release_storage import GitHubReleases, ReleaseStorageError, StoredFile, keep_copy, restore_copy

BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/150.0"}
SEED = json.loads((Path(__file__).parents[1] / "contenido/catalogo-inicial.json").read_text(encoding="utf-8"))


def windows_program(marker=b"a", library=False):
    """Ejecutable mínimo con cabeceras válidas; no contiene código."""
    head = b"MZ" + b"\0" * 58 + struct.pack("<I", 64)
    flags = 0x2022 if library else 0x0022
    coff = b"PE\0\0" + struct.pack("<HHIIIHH", 0x8664, 0, 0, 0, 0, 240, flags)
    return head + coff + struct.pack("<H", 0x20B) + b"\0" * 238 + marker * 4096


class InspectionTests(unittest.TestCase):
    def check(self, data, name, platform, version="1.0.0"):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "package"
            path.write_bytes(data)
            return inspect_package(path, name, platform, version)

    def test_windows_program_is_recognised_as_unsigned(self):
        info = self.check(windows_program(), "Setup.exe", "windows")
        self.assertEqual((info["signature_status"], info["loader_architecture"]), ("sin_firma", "x64"))

    def test_wrong_content_extension_and_libraries_are_rejected(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("hola.txt", "x" * 200)
        cases = [(b"<html>" * 50, "Setup.exe", "windows"), (windows_program(), "Setup.apk", "windows"), (windows_program(), "App.apk", "android"),
                 (archive.getvalue(), "App.apk", "android"), (windows_program(library=True), "Setup.exe", "windows"), (b"", "Setup.exe", "windows")]
        for data, name, platform in cases:
            with self.subTest(name=name, size=len(data)), self.assertRaises(PackageError):
                self.check(data, name, platform)

    def test_internal_tools_and_debug_builds_are_never_accepted(self):
        for name in ["AFCyber License Manager.exe", "Master Activation Manager.exe", "keygen.exe", "app-debug.apk", "Generador de licencias.exe"]:
            self.assertTrue(is_forbidden_name(name), name)
        for item in SEED["products"]:
            self.assertFalse(is_forbidden_name(item["name"]), item["name"])


class OfficialSourceTests(unittest.TestCase):
    def test_only_releases_of_the_official_repository(self):
        store = GitHubReleases("mrcarlos1990/afcyber-web-profesional")
        good = "https://github.com/mrcarlos1990/afcyber-web-profesional/releases/download/a-1.0.0/App-1.0.0.apk"
        self.assertEqual(store.url(store.key_from_url(good)), good)
        for bad in ["http://github.com/mrcarlos1990/afcyber-web-profesional/releases/download/a/App.apk", good.replace("mrcarlos1990", "otro"),
                    "https://github.com.example.net/x.apk", good.replace("App-1.0.0.apk", "../../x.apk"), good + "?a=1", "https://example.com/App.apk", ""]:
            with self.subTest(bad=bad), self.assertRaises(ReleaseStorageError):
                store.key_from_url(bad)


class DownloadCentreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.app = test_app.app_module.app
        saved = {k: self.app.config[k] for k in ("PRIVATE_STORAGE_ROOT", "RELEASE_STORAGE_PROVIDER")}
        self.addCleanup(self.app.config.update, saved)
        self.app.config.update(TESTING=True, PRIVATE_STORAGE_ROOT=self.temporary.name, RELEASE_STORAGE_PROVIDER="local")
        self.client = self.app.test_client()
        with self.app.app_context():
            db.drop_all()
            db.create_all()
            test_app.app_module.seed_database()
            product = Program(uuid="prueba", slug="programa-prueba", name="Programa Prueba", short_description="Ficticio", description="Ficticio",
                              category="Pruebas", status="publicado", is_active=True)
            db.session.add(product)
            db.session.flush()
            db.session.add(ProductProfile(product_id=product.id, commercial_status="DISPONIBLE"))
            db.session.commit()
            self.product = product.id
        self.token = self.login()

    def login(self):
        self.client.get("/admin/login")
        with self.client.session_transaction() as session:
            token = session["_csrf_token"]
        response = self.client.post("/admin/login", data={"_csrf_token": token, "email": "admin@example.com", "password": "StrongAdmin123"})
        self.assertEqual(response.status_code, 302)
        self.client.get("/admin/downloads")
        with self.client.session_transaction() as session:
            return session["_csrf_token"]

    def start(self, data, version="1.0.0", platform="windows", architecture="x64", name="Setup.exe"):
        return self.client.post("/admin/downloads/carga", data=dict(_csrf_token=self.token, product_id=self.product, platform=platform,
                                architecture=architecture, version=version, filename=name, size=len(data), release_notes="Notas"))

    def part(self, token, data, offset):
        return self.client.post(f"/admin/downloads/carga/{token}/parte", data={"_csrf_token": self.token, "offset": offset, "part": (io.BytesIO(data), "p")})

    def upload(self, data, version="1.0.0", **kw):
        token = self.start(data, version, **kw).get_json()["token"]
        half = len(data) // 2
        self.assertEqual(self.part(token, data[:half], 0).status_code, 200)
        self.assertEqual(self.part(token, data[half:], half).status_code, 200)
        return self.client.post(f"/admin/downloads/carga/{token}/finalizar", data={"_csrf_token": self.token})

    def act(self, identifier, action, **values):
        return self.client.post(f"/admin/downloads/version/{identifier}/{action}", data={"_csrf_token": self.token, **values})

    def release(self, version, platform="windows"):
        with self.app.app_context():
            return ProductRelease.query.filter_by(product_id=self.product, version=version, platform_code=platform).one().id

    def publish(self, data, version, **kw):
        self.assertEqual(self.upload(data, version, **kw).status_code, 201)
        identifier = self.release(version, kw.get("platform", "windows"))
        self.act(identifier, "publicar", verified="on")
        return identifier

    def visitor(self, path, **headers):
        return self.app.test_client().get(path, headers={**BROWSER, **headers})

    def test_publish_download_rollback_and_retire(self):
        one, two = windows_program(b"1"), windows_program(b"2")
        first = self.publish(one, "1.0.0")
        page = self.visitor("/descargas").get_data(as_text=True)
        self.assertIn("Descargar EXE para Windows", page)
        link = "/descargar/programa-prueba/windows"
        response = self.visitor(link)
        self.assertEqual(hashlib.sha256(response.data).digest(), hashlib.sha256(one).digest())
        self.assertIn("attachment", response.headers["Content-Disposition"])
        self.assertIn("Programa-Prueba-1.0.0-Windows-x64.exe", response.headers["Content-Disposition"])
        self.publish(two, "2.0.0")
        self.assertEqual(self.visitor(link).data, two)
        self.act(first, "publicar", verified="on")
        self.assertEqual(self.visitor(link).data, one)
        self.act(first, "retirar", confirm="on")
        self.assertEqual(self.visitor(link).status_code, 404)
        self.assertNotIn(link, self.visitor("/descargas").get_data(as_text=True))
        self.act(first, "publicar", verified="on")
        self.assertEqual(self.visitor(link).data, one)

    def test_draft_is_not_downloadable_and_publishing_needs_confirmation(self):
        self.assertEqual(self.upload(windows_program(), "1.0.0").status_code, 201)
        self.act(self.release("1.0.0"), "publicar")
        self.assertEqual(self.visitor("/descargar/programa-prueba/windows").status_code, 404)

    def test_failed_or_interrupted_upload_keeps_the_published_version(self):
        good = windows_program(b"1")
        self.publish(good, "1.0.0")
        self.assertEqual(self.upload(b"x" * 9000, "1.1.0").status_code, 422)
        data = windows_program(b"3")
        token = self.start(data, "1.2.0").get_json()["token"]
        self.part(token, data[:100], 0)
        again = self.part(token, data[:100], 0)
        self.assertEqual((again.status_code, again.get_json()["received"]), (409, 100))
        early = self.client.post(f"/admin/downloads/carga/{token}/finalizar", data={"_csrf_token": self.token})
        self.assertEqual(early.status_code, 409)
        self.assertEqual(self.visitor("/descargar/programa-prueba/windows").data, good)
        self.assertEqual(self.part(token, data[100:], 100).status_code, 200)
        self.assertEqual(self.client.post(f"/admin/downloads/carga/{token}/finalizar", data={"_csrf_token": self.token}).status_code, 201)

    def test_updating_android_leaves_windows_untouched(self):
        windows = windows_program(b"w")
        self.publish(windows, "1.0.0")
        info = dict(package_id="com.example.prueba", version_name="1.0.0", version_code=1, min_os="Android 8.0 o superior", signature_status="verificada",
                    signature_detail="Firma de Android v2 comprobada", signer_sha256="a" * 64, signer_name="CN=Prueba", mime_type="application/vnd.android.package-archive", extension="apk")
        android = dict(platform="android", architecture="universal", name="App.apk")
        with patch("enterprise_downloads.inspect_package", side_effect=lambda *a: {**info, "warnings": []}):
            self.publish(b"A" * 500, "1.0.0", **android)
        with patch("enterprise_downloads.inspect_package", side_effect=lambda *a: {**info, "warnings": [], "signer_sha256": "b" * 64}):
            self.assertEqual(self.upload(b"B" * 500, "1.1.0", **android).status_code, 422)
        self.assertEqual(self.visitor("/descargar/programa-prueba/windows").data, windows)
        apk = self.visitor("/descargar/programa-prueba/android")
        self.assertEqual((apk.data, apk.mimetype), (b"A" * 500, "application/vnd.android.package-archive"))

    def test_resume_and_statistics_count_once_and_ignore_robots(self):
        data = windows_program(b"r")
        self.publish(data, "1.0.0")
        link = "/descargar/programa-prueba/windows"
        partial = self.visitor(link, Range="bytes=100-")
        self.assertEqual((partial.status_code, partial.data), (206, data[100:]))
        for _ in range(3):
            self.visitor(link).data
        self.app.test_client().get(link, headers={"User-Agent": "Googlebot/2.1"}).data
        with self.app.app_context():
            totals = [event.outcome for event in DownloadEvent.query.filter_by(item_type="enterprise_release")]
        self.assertEqual(sorted(totals), ["solicitud", "transferencia"])

    def test_altered_file_is_withheld(self):
        self.publish(windows_program(b"z"), "1.0.0")
        path = next(Path(self.temporary.name).glob("releases/*/*.exe"))
        path.write_bytes(windows_program(b"y"))
        self.assertEqual(self.visitor("/descargar/programa-prueba/windows").status_code, 409)

    def test_anonymous_and_missing_csrf_cannot_upload(self):
        visitor = self.app.test_client()
        visitor.get("/admin/login")
        with visitor.session_transaction() as session:
            token = session["_csrf_token"]
        for path in ["/admin/downloads/carga", "/admin/downloads/vincular", "/admin/downloads/version/1/publicar", "/admin/enterprise/textos"]:
            response = visitor.post(path, data={"_csrf_token": token})
            self.assertIn(response.status_code, {302, 401, 403}, path)
        self.assertIn(self.client.post("/admin/downloads/carga", data={}).status_code, {400, 403})
        self.assertEqual(self.start(windows_program(), name="AFCyber License Manager.exe").status_code, 422)

    def test_every_product_page_and_qr_uses_the_official_address(self):
        self.assertEqual(self.visitor("/programas/programa-prueba").status_code, 200)
        self.assertEqual(self.visitor("/programas/programa-prueba/qr.svg").mimetype, "image/svg+xml")
        page = self.visitor("/descargas").get_data(as_text=True)
        self.assertIn("Solicitar disponibilidad", page)
        self.assertNotIn('href=""', page)
        self.assertNotIn('href="#"', page)

    def test_old_loans_link_reaches_the_published_release(self):
        with self.app.app_context():
            db.session.get(Program, self.product).slug = "prestamos-enterprise"
            db.session.add(ProductRelease(product_id=self.product, version="1.0.0", platform="Android", platform_code="android", architecture="universal",
                                          status="publicado", published=True, is_current=True, provider="local", file_path="releases/x/App.apk", sha256="a" * 64))
            db.session.commit()
        response = self.visitor("/descargar/afcyber-prestamos/android")
        self.assertEqual((response.status_code, response.location), (302, "/descargar/prestamos-enterprise/android"))

    def test_small_files_survive_an_ephemeral_disk(self):
        with self.app.app_context(), patch.dict("os.environ", {"DATABASE_FILE_COPIES": "1"}):
            path = Path(self.temporary.name) / "manuals" / "guia.pdf"
            path.parent.mkdir()
            path.write_bytes(b"%PDF-guia")
            keep_copy(self.temporary.name, path)
            db.session.commit()
            path.unlink()
            self.assertTrue(restore_copy(self.temporary.name, path))
            self.assertEqual(path.read_bytes(), b"%PDF-guia")
            db.session.get(StoredFile, "manuals/guia.pdf").data = b"otro"
            db.session.commit()
            path.unlink()
            self.assertFalse(restore_copy(self.temporary.name, path))

    def test_site_texts_are_editable_and_escaped(self):
        from site_content import DEFAULTS
        self.assertEqual(self.client.get("/admin/enterprise/textos").status_code, 200)
        values = {**DEFAULTS, "_csrf_token": self.token, "inicio.titulo": "Vende <b>más</b>"}
        self.assertIn("inicio.titulo", DEFAULTS)
        self.assertEqual(self.client.post("/admin/enterprise/textos", data=values).status_code, 302)
        page = self.visitor("/").get_data(as_text=True)
        self.assertIn("Vende &lt;b&gt;más&lt;/b&gt;", page)
        self.assertNotIn("Vende <b>más</b>", page)


class DatabaseTransportTests(unittest.TestCase):
    def test_supabase_connection_is_always_verified(self):
        from sqlalchemy.engine import make_url
        verified = test_app.app_module.verified_database_url
        base = "postgresql+psycopg://u:p%40ss@aws-1-us-east-1.pooler.supabase.com:5432/postgres"
        for url in (base, base + "?sslmode=require"):
            result = make_url(verified(url))
            self.assertEqual((result.query["sslmode"], result.password), ("verify-full", "p@ss"))
            self.assertTrue(Path(result.query["sslrootcert"]).is_file())
        other = "postgresql+psycopg://u:p@db.example.com/x"
        self.assertEqual(verified(other), other)


class InitialCatalogueTests(unittest.TestCase):
    def test_seed_files_exist_and_contain_no_internal_tools(self):
        root = Path(__file__).parents[1]
        text = json.dumps(SEED, ensure_ascii=False)
        self.assertNotRegex(text, r"(?i)contraseña\s*:|password|\\\\Users\\\\|D:\\\\")
        for manual in (root / "contenido/manuales").iterdir():
            self.assertTrue(manual.read_bytes().startswith(b"%PDF"))


if __name__ == "__main__":
    unittest.main()
