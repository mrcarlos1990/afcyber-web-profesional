import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from werkzeug.datastructures import FileStorage
import test_app
from extensions import db
from models import Program
from enterprise_media import ProductImage
from enterprise_storage import LocalStorage, SupabaseStorage, StorageError, optimize_image, safe_key


def sample():
    stream=io.BytesIO();Image.new("RGB",(600,400),"blue").save(stream,"PNG");stream.seek(0);return stream


class StorageTests(unittest.TestCase):
    def test_local_storage_survives_new_instance_and_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as root:
            store=LocalStorage(root);store.put("1/image.webp",b"example")
            self.assertEqual(LocalStorage(root).get("1/image.webp"),b"example")
            with self.assertRaises(StorageError):store.put("1/image.webp",b"changed")
            self.assertEqual(store.get("1/image.webp"),b"example")
            for key in ["../private", "/absolute", "a/../b", "a\\b", "a/%2e%2e/x"]:
                with self.assertRaises(StorageError):store.get(key)

    def test_image_validation_checks_content_and_proportions(self):
        data,w,h=optimize_image(FileStorage(stream=sample(),filename="capture.png"))
        self.assertEqual((w,h),(600,400));self.assertTrue(data.startswith(b"RIFF"))
        with self.assertRaises(StorageError):optimize_image(FileStorage(stream=io.BytesIO(b"<script>alert(1)</script>"),filename="capture.png"))
        with self.assertRaises(StorageError):optimize_image(FileStorage(stream=sample(),filename="capture.svg"))

    def test_supabase_refuses_public_bucket_and_non_https_configuration(self):
        with self.assertRaises(StorageError):SupabaseStorage("http://example.com","test")
        store=SupabaseStorage("https://example.supabase.co","synthetic-test-token")
        with patch.object(store,"request",return_value=json.dumps({"public":True}).encode()):
            with self.assertRaises(StorageError):store.put("1/image.webp",b"data")

    def test_supabase_upload_is_immutable_and_verified_without_live_network(self):
        store=SupabaseStorage("https://example.supabase.co","synthetic-test-token")
        with patch.object(store,"request",side_effect=[b'{"public":false}',b'{}',b'contents']) as call:
            store.put("1/image.webp",b"contents")
            self.assertEqual(call.call_args_list[1].args[:2],("POST","/object/product-images/1/image.webp"))
        with patch.object(store,"request",side_effect=[b'{"public":false}',b'{}',b'changed']):
            with self.assertRaises(StorageError):store.put("1/image.webp",b"contents")


    def test_new_secret_api_keys_are_not_sent_as_bearer_jwt(self):
        store=SupabaseStorage("https://example.supabase.co","sb_secret_"+"synthetic")
        with patch.object(store.opener,"open",return_value=io.BytesIO(b"ok")) as call:
            self.assertEqual(store.get("1/image.webp"),b"ok")
            request=call.call_args.args[0]
            self.assertIsNone(request.get_header("Authorization"))
            self.assertEqual(request.get_header("Apikey"),"sb_secret_"+"synthetic")


class GalleryTests(unittest.TestCase):
    setUp=test_app.AppTests.setUp
    tearDown=test_app.AppTests.tearDown
    login=test_app.AppTests.login
    csrf_token=test_app.AppTests.csrf_token

    def product(self):
        with self.app.app_context():
            p=Program(uuid="enterprise-test-product",slug="enterprise-test-product",name="Producto de prueba",short_description="Descripción verificada",description="Descripción de prueba",is_active=True,status="publicado")
            db.session.add(p);db.session.commit();return p.id

    def test_gallery_upload_requires_admin_csrf_and_authenticity(self):
        pid=self.product();path=f"/admin/enterprise/productos/{pid}/galeria"
        self.assertEqual(self.client.get(path).status_code,302)
        self.login();token=self.csrf_token(path)
        self.assertEqual(self.client.post(path,data={}).status_code,400)
        self.assertEqual(self.client.post(path,data={"_csrf_token":token,"title":"Captura","alt":"Pantalla de prueba","images":(sample(),"capture.png")},content_type="multipart/form-data").status_code,422)

    def test_hidden_images_are_private_and_publication_is_reversible(self):
        pid=self.product();path=f"/admin/enterprise/productos/{pid}/galeria";self.login();token=self.csrf_token(path)
        response=self.client.post(path,data={"_csrf_token":token,"title":"Captura","alt":"Pantalla de prueba","authentic":"on","images":(sample(),"capture.png")},content_type="multipart/form-data")
        self.assertEqual(response.status_code,302)
        with self.app.app_context():
            image=ProductImage.query.one();identifier=image.id;key=image.object_key
            self.assertFalse(image.visible);self.assertEqual(image.width,600)
        public=self.app.test_client()
        self.assertEqual(public.get("/suite/imagen/"+identifier).status_code,404)
        update={"_csrf_token":token,"title":"Captura","alt":"Pantalla de prueba","description":"","position":"1","visible":"on","is_cover":"on"}
        self.assertEqual(self.client.post("/admin/enterprise/imagenes/"+identifier,data=update).status_code,302)
        response=public.get("/suite/imagen/"+identifier);self.assertEqual(response.status_code,200);self.assertEqual(response.mimetype,"image/webp");self.assertIn("no-store",response.headers["Cache-Control"])
        self.assertIn("Pantalla de prueba",public.get("/programas/enterprise-test-product").get_data(as_text=True))
        update.pop("visible");self.client.post("/admin/enterprise/imagenes/"+identifier,data=update)
        self.assertEqual(public.get("/suite/imagen/"+identifier).status_code,404)
        self.assertTrue((Path(self.app.config["PRIVATE_STORAGE_ROOT"])/"enterprise-media"/key).is_file())

    def test_catalog_can_publish_without_installer_and_does_not_create_fake_download(self):
        path="/admin/enterprise/productos";self.login();token=self.csrf_token(path)
        payload={"_csrf_token":token,"name":"Producto verificado","slug":"producto-verificado","short_description":"Descripción","description":"Características verificadas","status":"publicado","verified":"on"}
        self.assertEqual(self.client.post(path,data=payload).status_code,302)
        html=self.client.get("/suite").get_data(as_text=True);self.assertIn("Producto verificado",html)
        html=self.client.get("/programas/producto-verificado").get_data(as_text=True);self.assertNotIn('href="/descargar/programa/producto-verificado"',html)
        self.assertNotIn("Producto verificado",self.client.get("/descargas/programas").get_data(as_text=True))
        self.assertEqual(self.client.post(path,data=payload).status_code,422)
