"""Regression cases reconciled from the original Android module; synthetic APKs only."""
import io
import zipfile
import unittest
from pathlib import Path
from sqlalchemy.exc import IntegrityError
import test_app
import app as app_module
import enterprise_android as android
from extensions import db
from models import AndroidAppVersion,AdminAuditEvent,DownloadEvent


class AndroidReconciliationTests(unittest.TestCase):
    setUp=test_app.AppTests.setUp
    tearDown=test_app.AppTests.tearDown
    login=test_app.AppTests.login
    csrf_token=test_app.AppTests.csrf_token
    def apk_bytes(self, package_name="do.afcyber.prestamos"):
            payload = io.BytesIO()
            with zipfile.ZipFile(payload, "w") as archive:
                archive.writestr("AndroidManifest.xml", f"<manifest package='{package_name}' />")
                archive.writestr("classes.dex", b"dex\n035\0")
            payload.seek(0)
            return payload.getvalue()

    def upload_android_apk(self, version="1.0.0", publish=True, content=None, filename="app-release.apk"):
            self.login()
            token = self.csrf_token("/admin/applications/afcyber-prestamos")
            return self.client.post(
                "/admin/applications/afcyber-prestamos",
                data={
                    "_csrf_token": token,
                    "version": version,
                    "published_on": "2026-10-23",
                    "min_sdk": "26",
                    "description": "Versión administrativa para operaciones de crédito.",
                    "release_notes": "Versión release verificada antes de cargar.",
                    "is_public": "on" if publish else "",
                    "apk_file": (io.BytesIO(content if content is not None else self.apk_bytes()), filename),
                },
                content_type="multipart/form-data",
            )

    def test_afcyber_prestamos_legal_pages_content_seo_and_links(self):
            privacy = self.client.get("/privacidad/afcyber-prestamos")
            deletion = self.client.get("/eliminar-datos/afcyber-prestamos")
            self.assertEqual(privacy.status_code, 200)
            self.assertEqual(deletion.status_code, 200)
            privacy_html = privacy.get_data(as_text=True)
            deletion_html = deletion.get_data(as_text=True)

            self.assertIn("<title>Política de Privacidad | AFCyber Préstamos Enterprise</title>", privacy_html)
            self.assertIn(
                '<meta name="description" content="Política de privacidad de AFCyber Préstamos Enterprise. Información sobre almacenamiento local, seguridad, licenciamiento, cámara QR, Bluetooth, respaldos y eliminación de datos.">',
                privacy_html,
            )
            self.assertIn(
                '<link rel="canonical" href="https://afcybersolutions.com.do/privacidad/afcyber-prestamos">',
                privacy_html,
            )
            self.assertIn("Política de Privacidad — AFCyber Préstamos Enterprise", privacy_html)
            self.assertIn("La base de datos comercial local no cuenta actualmente con cifrado integral propio de la base de datos.", privacy_html)
            self.assertIn("Consultar instrucciones para eliminar los datos de AFCyber Préstamos Enterprise", privacy_html)
            self.assertIn('mailto:soporte@afcybersolutions.com.do', privacy_html)
            self.assertIn('mailto:info@afcybersolutions.com.do', privacy_html)
            self.assertIn("https://afcybersolutions.com.do/", privacy_html)

            self.assertIn("<title>Eliminación de Datos | AFCyber Préstamos Enterprise</title>", deletion_html)
            self.assertIn(
                '<meta name="description" content="Información e instrucciones para eliminar los datos almacenados localmente por AFCyber Préstamos Enterprise.">',
                deletion_html,
            )
            self.assertIn(
                '<link rel="canonical" href="https://afcybersolutions.com.do/eliminar-datos/afcyber-prestamos">',
                deletion_html,
            )
            self.assertIn("Eliminación de Datos — AFCyber Préstamos Enterprise", deletion_html)
            self.assertIn("La eliminación es irreversible respecto de los datos locales afectados.", deletion_html)
            self.assertIn("Ver Política de Privacidad de AFCyber Préstamos Enterprise", deletion_html)
            self.assertIn('mailto:soporte@afcybersolutions.com.do', deletion_html)
            self.assertIn('mailto:info@afcybersolutions.com.do', deletion_html)
            self.assertIn("https://afcybersolutions.com.do/", deletion_html)

            combined = privacy_html + deletion_html
            self.assertNotRegex(combined, r"soporte@afcybersolutions\.com(?!\.do)")
            self.assertNotRegex(combined, r"https?://(?:www\.)?afcybersolutions\.com(?!\.do)")
            self.assertNotIn("www.afcybersolutions.com.do", combined)

    def test_product_page_without_public_apk_has_no_broken_download(self):
            response = self.client.get("/productos/afcyber-prestamos")
            self.assertEqual(response.status_code, 200)
            html = response.get_data(as_text=True)
            self.assertIn("<title>AFCyber Préstamos Enterprise para Android | AFCyber Solutions</title>", html)
            self.assertIn("Descarga no publicada", html)
            self.assertNotIn('/descargar/afcyber-prestamos/android"', html)
            self.assertIn("/privacidad/afcyber-prestamos", html)
            self.assertIn("/eliminar-datos/afcyber-prestamos", html)
            self.assertIn("mailto:soporte@afcybersolutions.com.do", html)
            self.assertIn("mailto:info@afcybersolutions.com.do", html)
            self.assertIn("https://afcybersolutions.com.do/", html)

    def test_android_admin_requires_auth_and_rejects_invalid_files(self):
            self.assertIn("/admin/login", self.client.get("/admin/applications/afcyber-prestamos").headers["Location"])
            self.login()
            token = self.csrf_token("/admin/applications/afcyber-prestamos")
            for filename, content in [("not-apk.txt", b"not an apk"), ("empty.apk", b""), ("invalid.apk", b"not a zip")]:
                response = self.client.post(
                    "/admin/applications/afcyber-prestamos",
                    data={"_csrf_token": token, "version": "1.0.0", "apk_file": (io.BytesIO(content), filename)},
                    content_type="multipart/form-data",
                )
                self.assertEqual(response.status_code, 302)
            with self.app.app_context():
                self.assertEqual(AndroidAppVersion.query.count(), 0)

    def test_android_apk_upload_publishes_sha256_and_downloads_private_file(self):
            content = self.apk_bytes("do.afcyber.v100")
            response = self.upload_android_apk(version="1.0.0", content=content)
            self.assertEqual(response.status_code, 302)
            with self.app.app_context():
                item = AndroidAppVersion.query.one()
                self.assertTrue(item.is_public)
                self.assertEqual(item.status, "publicado")
                self.assertEqual(item.file_size, len(content))
                self.assertEqual(item.sha256, app_module.sha256_bytes(content))
                self.assertTrue(item.file_path.startswith("android-apks/afcyber-prestamos/"))
                self.assertNotIn("static", item.file_path)
                self.assertTrue(app_module.private_path(item.file_path).is_file())
                self.assertEqual(AdminAuditEvent.query.filter_by(action="android_apk_uploaded").count(), 1)

            product = self.client.get("/productos/afcyber-prestamos").get_data(as_text=True)
            self.assertIn("v1.0.0", product)
            self.assertIn("Android 8.0 o superior", product)
            self.assertIn(app_module.sha256_bytes(content), product)
            self.assertIn("Descripción de la versión", product)

            download = self.client.get("/descargar/afcyber-prestamos/android")
            self.assertEqual(download.status_code, 200)
            self.assertEqual(download.data, content)
            self.assertEqual(download.mimetype, "application/vnd.android.package-archive")
            self.assertIn("AFCyber-Prestamos-Enterprise-v1.0.0.apk", download.headers["Content-Disposition"])
            self.assertNotIn("..", download.headers["Content-Disposition"])
            self.assertNotIn("/", download.headers["Content-Disposition"])
            download.close()
            with self.app.app_context():
                self.assertEqual(DownloadEvent.query.filter_by(item_type="android_apk").count(), 1)

    def test_android_private_version_is_not_downloadable_and_only_one_is_public(self):
            first = self.upload_android_apk(version="1.0.0", publish=False, content=self.apk_bytes("do.afcyber.v100"))
            self.assertEqual(first.status_code, 302)
            self.assertEqual(self.client.get("/descargar/afcyber-prestamos/android").status_code, 404)
            second = self.upload_android_apk(version="1.0.1", publish=True, content=self.apk_bytes("do.afcyber.v101"))
            self.assertEqual(second.status_code, 302)
            with self.app.app_context():
                versions = AndroidAppVersion.query.order_by(AndroidAppVersion.version).all()
                self.assertEqual(len(versions), 2)
                self.assertFalse(versions[0].is_public)
                self.assertEqual(versions[0].status, "anterior")
                self.assertTrue(versions[1].is_public)
                versions[1].file_path = "../outside.apk"
                db.session.commit()
            self.assertEqual(self.client.get("/descargar/afcyber-prestamos/android").status_code, 404)

    def test_android_admin_can_update_and_unpublish_without_deleting_file(self):
            self.assertEqual(self.upload_android_apk(content=self.apk_bytes("do.afcyber.edit")).status_code, 302)
            with self.app.app_context():
                item = AndroidAppVersion.query.one()
                item_id = item.id
                stored_path = item.file_path
                original_hash = item.sha256
            token = self.csrf_token("/admin/applications/afcyber-prestamos")
            response = self.client.post(
                f"/admin/applications/afcyber-prestamos/{item_id}",
                data={
                    "_csrf_token": token,
                    "version": "1.0.1",
                    "published_on": "2026-10-23",
                    "min_sdk": "26",
                    "status": "publicado",
                    "description": "Descripción actualizada.",
                    "release_notes": "Correcciones de estabilidad.",
                    "is_public": "on",
                },
            )
            self.assertEqual(response.status_code, 302)
            with self.app.app_context():
                item = AndroidAppVersion.query.get(item_id)
                self.assertEqual(item.version, "1.0.1")
                self.assertEqual(item.sha256, original_hash)
                self.assertTrue(app_module.private_path(stored_path).is_file())
                self.assertEqual(item.description, "Descripción actualizada.")
            token = self.csrf_token("/admin/applications/afcyber-prestamos")
            response = self.client.post(
                f"/admin/applications/afcyber-prestamos/{item_id}/unpublish",
                data={"_csrf_token": token},
            )
            self.assertEqual(response.status_code, 302)
            self.assertEqual(self.client.get("/descargar/afcyber-prestamos/android").status_code, 404)
            with self.app.app_context():
                item = AndroidAppVersion.query.get(item_id)
                self.assertFalse(item.is_public)
                self.assertEqual(item.status, "borrador")
                self.assertTrue(app_module.private_path(item.file_path).is_file())
                self.assertEqual(AdminAuditEvent.query.filter_by(action="android_apk_unpublished").count(), 1)

    def test_android_cannot_publish_missing_file_or_unverified_signature_when_required(self):
            self.assertEqual(self.upload_android_apk(publish=False).status_code, 302)
            with self.app.app_context():
                item = AndroidAppVersion.query.one()
                item.file_path = "android-apks/afcyber-prestamos/missing.apk"
                db.session.commit()
                item_id = item.id
            token = self.csrf_token("/admin/applications/afcyber-prestamos")
            response = self.client.post(
                f"/admin/applications/afcyber-prestamos/{item_id}",
                data={
                    "_csrf_token": token,
                    "version": "1.0.0",
                    "min_sdk": "26",
                    "status": "publicado",
                    "is_public": "on",
                },
            )
            self.assertEqual(response.status_code, 302)
            with self.app.app_context():
                item = AndroidAppVersion.query.get(item_id)
                self.assertFalse(item.is_public)
                self.assertEqual(item.status, "borrador")

            with self.app.app_context():
                item.file_path = "android-apks/afcyber-prestamos/available.apk"
                Path(app_module.PRIVATE_STORAGE / item.file_path).parent.mkdir(parents=True, exist_ok=True)
                Path(app_module.PRIVATE_STORAGE / item.file_path).write_bytes(self.apk_bytes())
                db.session.commit()
            previous_requirement = android.REQUIRE_APK_SIGNATURE
            android.REQUIRE_APK_SIGNATURE = True
            try:
                token = self.csrf_token("/admin/applications/afcyber-prestamos")
                response = self.client.post(
                    f"/admin/applications/afcyber-prestamos/{item_id}",
                    data={
                        "_csrf_token": token,
                        "version": "1.0.0",
                        "min_sdk": "26",
                        "status": "publicado",
                        "is_public": "on",
                    },
                )
                self.assertEqual(response.status_code, 302)
                with self.app.app_context():
                    item = AndroidAppVersion.query.get(item_id)
                    self.assertFalse(item.is_public)
                    self.assertEqual(item.status, "borrador")
            finally:
                android.REQUIRE_APK_SIGNATURE = previous_requirement

    def test_android_public_version_constraint_prevents_concurrent_duplicate_publication(self):
            with self.app.app_context():
                db.session.add_all([
                    AndroidAppVersion(
                        uuid=app_module.make_uuid(),
                        app_slug="same-app",
                        version="1.0.0",
                        file_path="android-apks/one.apk",
                        sha256="a" * 64,
                        is_public=True,
                        status="publicado",
                    ),
                    AndroidAppVersion(
                        uuid=app_module.make_uuid(),
                        app_slug="same-app",
                        version="1.0.1",
                        file_path="android-apks/two.apk",
                        sha256="b" * 64,
                        is_public=True,
                        status="publicado",
                    ),
                ])
                with self.assertRaises(IntegrityError):
                    db.session.commit()
                db.session.rollback()
