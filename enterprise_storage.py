"""Provider-independent immutable image storage. Credentials never leave the backend."""
import hashlib
import io
import json
import re
import secrets
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit, parse_qs
from urllib.request import Request, build_opener, HTTPRedirectHandler
from PIL import Image, ImageOps, UnidentifiedImageError


class StorageError(RuntimeError):
    def __init__(self,message,status_code=None):
        super().__init__(message)
        self.status_code=status_code


def safe_key(key):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_.-]+)*", key) or any(p in {".", ".."} for p in key.split("/")):
        raise StorageError("Referencia de archivo inválida.")
    return key


def optimize_image(upload):
    if Path(upload.filename or "").suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
        raise StorageError("Solo se admiten imágenes JPG, PNG o WebP.")
    data = upload.read(8 * 1024 * 1024 + 1)
    if not data or len(data) > 8 * 1024 * 1024:
        raise StorageError("La imagen debe ocupar como máximo 8 MB.")
    try:
        with Image.open(io.BytesIO(data)) as original:
            if original.format not in {"JPEG", "PNG", "WEBP"} or original.width * original.height > 24000000:
                raise StorageError("Formato o dimensiones de imagen no admitidos.")
            original.verify()
        with Image.open(io.BytesIO(data)) as original:
            image = ImageOps.exif_transpose(original).convert("RGBA" if "A" in original.getbands() else "RGB")
            image.thumbnail((1920, 1920))
            output = io.BytesIO()
            image.save(output, format="WEBP", quality=85, method=4)
            return output.getvalue(), image.width, image.height
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError) as exc:
        raise StorageError("El contenido no es una imagen válida.") from exc


class LocalStorage:
    provider = "local"

    def __init__(self, root):
        self.root = Path(root).resolve()

    def path(self, key):
        target = (self.root / safe_key(key)).resolve()
        if not target.is_relative_to(self.root):
            raise StorageError("Referencia fuera del almacenamiento.")
        return target

    def put(self, key, data):
        target = self.path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with target.open("xb") as f:
                f.write(data)
        except FileExistsError as exc:
            raise StorageError("El archivo ya existe; no se sobrescribe.") from exc
        if hashlib.sha256(target.read_bytes()).digest() != hashlib.sha256(data).digest():
            raise StorageError("No se pudo verificar la integridad del archivo.")

    def get(self, key):
        try:
            return self.path(key).read_bytes()
        except OSError as exc:
            raise StorageError("Archivo no disponible.") from exc


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise StorageError("El proveedor devolvió una redirección inesperada.")


class SupabaseStorage:
    provider = "supabase"

    def __init__(self, project_url, backend_key, bucket="product-images"):
        parsed = urlsplit(project_url)
        if (parsed.scheme != "https" or not parsed.hostname or not parsed.hostname.endswith(".supabase.co")
                or parsed.username or parsed.password or parsed.port not in {None, 443} or parsed.path not in {"", "/"}
                or parsed.query or parsed.fragment or not backend_key or bucket not in {"product-images", "afcyber-enterprise-v2-test"}):
            raise StorageError("Configuración de Supabase Storage inválida.")
        self.url = project_url.rstrip("/") + "/storage/v1"
        self.key = backend_key
        self.bucket = bucket
        self.opener = build_opener(NoRedirect())

    def request(self, method, path, data=None, json_body=False):
        headers = {"apikey": self.key,
                   "Content-Type": "application/json" if json_body else "image/webp", "x-upsert": "false"}
        # New Supabase secret API keys are opaque, not JWT bearer tokens.
        if not self.key.startswith("sb_secret_"):
            headers["Authorization"] = "Bearer " + self.key
        try:
            with self.opener.open(Request(self.url + path, data=data, headers=headers, method=method), timeout=20) as response:
                result = response.read(10 * 1024 * 1024 + 1)
                if len(result) > 10 * 1024 * 1024:
                    raise StorageError("Respuesta de almacenamiento demasiado grande.")
                return result
        except HTTPError as exc:
            raise StorageError("No se pudo completar la operación de almacenamiento.",status_code=exc.code) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise StorageError("No se pudo completar la operación de almacenamiento.") from exc

    def put(self, key, data):
        # All gallery objects stay private in Storage. Flask enforces publication and permissions.
        try:
            config = json.loads(self.request("GET", "/bucket/" + self.bucket))
        except (ValueError, TypeError) as exc:
            raise StorageError("No se pudo verificar la privacidad del bucket.") from exc
        if config.get("public") is not False:
            raise StorageError("product-images debe ser privado para proteger borradores y capturas ocultas.")
        self.request("POST", "/object/" + self.bucket + "/" + quote(safe_key(key), safe="/"), data)
        if hashlib.sha256(self.get(key)).digest() != hashlib.sha256(data).digest():
            raise StorageError("El archivo remoto no superó la verificación de integridad.")

    def signed_url(self, key, expires_in=60):
        """Backend primitive; callers must authorize access before invoking it."""
        if type(expires_in) is not int or not 1 <= expires_in <= 300:
            raise StorageError("La validez debe estar entre 1 y 300 segundos.")
        encoded = quote(safe_key(key), safe="/")
        try:
            bucket = json.loads(self.request("GET", "/bucket/" + self.bucket))
            if bucket.get("public") is not False:
                raise StorageError("No se firman objetos de un bucket publico.")
            result = json.loads(self.request("POST", "/object/sign/" + self.bucket + "/" + encoded,
                json.dumps({"expiresIn": expires_in}).encode(), json_body=True))
            relative = result.get("signedURL") or result.get("signedUrl")
            if not isinstance(relative, str) or len(relative) > 16384:
                raise StorageError("Respuesta de firma invalida.")
            value = self.url + relative if relative.startswith("/object/sign/") else relative
            parsed, expected = urlsplit(value), urlsplit(self.url)
            expected_path = expected.path + "/object/sign/" + self.bucket + "/" + encoded
            if parsed.scheme != "https" or parsed.netloc != expected.netloc or parsed.path != expected_path or parsed.fragment or not parse_qs(parsed.query).get("token"):
                raise StorageError("El enlace firmado no corresponde al objeto solicitado.")
            return value
        except (ValueError, TypeError, AttributeError) as exc:
            raise StorageError("No se pudo validar el enlace firmado.") from exc


    def get(self, key):
        return self.request("GET", "/object/authenticated/" + self.bucket + "/" + quote(safe_key(key), safe="/"))


def storage_for(provider, config):
    if provider == "local":
        return LocalStorage(Path(config["PRIVATE_STORAGE_ROOT"]) / "enterprise-media")
    if provider == "supabase":
        return SupabaseStorage(config.get("SUPABASE_STORAGE_URL", ""), config.get("SUPABASE_STORAGE_BACKEND_KEY", ""), config.get("SUPABASE_STORAGE_BUCKET", "product-images"))
    if provider == "static":
        return LocalStorage(Path(__file__).resolve().parent / "static/images/productos")
    raise StorageError("Proveedor de almacenamiento no admitido.")
