"""Destinos de los instaladores publicados y copias duraderas de archivos pequeños.

local   carpeta privada; duradera solo si PRIVATE_STORAGE_ROOT está en un disco persistente.
github  GitHub Releases del repositorio oficial; no entra en el historial de Git.
"""
import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from extensions import db
from models import utc_now

MAX_PACKAGE_BYTES = int(os.getenv("MAX_PACKAGE_MB", "600")) * 1024 * 1024
MAX_COPY_BYTES = 25 * 1024 * 1024
TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,180}\.(?:apk|exe|msi)")


class ReleaseStorageError(RuntimeError):
    """Mensaje apto para mostrar en el panel; nunca incluye credenciales."""


class StoredFile(db.Model):
    """Copia de manuales e imágenes para que sobrevivan a un reinicio sin disco persistente."""
    __tablename__ = "enterprise_stored_file"
    key = db.Column(db.String(255), primary_key=True)
    data = db.Column(db.LargeBinary, nullable=False)
    sha256 = db.Column(db.String(64), nullable=False)
    byte_size = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)


def copies_enabled():
    default = "0" if os.getenv("FLASK_DEBUG", "0").lower() in {"1", "true", "yes", "on"} else "1"
    return os.getenv("DATABASE_FILE_COPIES", default) == "1"


def keep_copy(root, path):
    """Añade la copia a la transacción actual; se guarda con el registro que la usa."""
    path = Path(path)
    if not copies_enabled() or path.stat().st_size > MAX_COPY_BYTES:
        return
    data = path.read_bytes()
    key = path.resolve().relative_to(Path(root).resolve()).as_posix()
    db.session.merge(StoredFile(key=key, data=data, sha256=hashlib.sha256(data).hexdigest(), byte_size=len(data)))


def restore_copy(root, path):
    """Recupera un archivo local perdido. Devuelve True si está disponible."""
    path = Path(path)
    if path.is_file():
        return True
    if not copies_enabled():
        return False
    try:
        key = path.resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return False
    item = db.session.get(StoredFile, key)
    if item is None or hashlib.sha256(item.data).hexdigest() != item.sha256:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + os.urandom(6).hex())
    temporary.write_bytes(item.data)
    os.replace(temporary, path)
    return True


class LocalReleases:
    provider = "local"

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.folder = self.root / "releases"

    def path(self, key):
        target = (self.root / (key or "")).resolve()
        if not target.is_relative_to(self.folder.resolve()):
            raise ReleaseStorageError("Referencia de instalador no válida.")
        return target

    def store(self, source, tag, name, mime, digest, notes):
        key = f"releases/{tag}-{os.urandom(6).hex()}/{name}"
        target = self.path(key)
        target.parent.mkdir(parents=True, exist_ok=False)
        shutil.move(str(source), target)
        return key

    def check(self, key, size, digest):
        from package_inspection import sha256_path
        path = self.path(key)
        if not path.is_file():
            raise ReleaseStorageError("El instalador no está en el almacenamiento. Súbelo de nuevo.")
        if path.stat().st_size != size or sha256_path(path) != digest:
            raise ReleaseStorageError("El instalador almacenado no coincide con su SHA-256.")

    def set_public(self, key, public):
        """La publicación se controla en la base de datos: la carpeta siempre es privada."""

    def downloads(self, key):
        return None


class _GitHubOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        if target.scheme != "https" or not (target.hostname or "").endswith(".githubusercontent.com"):
            raise ReleaseStorageError("El destino de la descarga no es oficial.")
        # El token no viaja a otro servidor.
        clean = {k: v for k, v in req.header_items() if k.lower() != "authorization"}
        return Request(newurl, headers=clean, method=req.get_method())


class GitHubReleases:
    provider = "github"

    def __init__(self, repository, token=""):
        if not re.fullmatch(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}", repository or ""):
            raise ReleaseStorageError("Falta el repositorio oficial de descargas.")
        self.repository, self.token = repository, token
        self.opener = build_opener(_GitHubOnly())

    @staticmethod
    def split(key):
        tag, _, name = (key or "").partition("/")
        if not TAG.fullmatch(tag) or not NAME.fullmatch(name):
            raise ReleaseStorageError("Referencia de instalador no válida.")
        return tag, name

    def url(self, key):
        tag, name = self.split(key)
        return f"https://github.com/{self.repository}/releases/download/{quote(tag)}/{quote(name)}"

    def key_from_url(self, value):
        """Solo acepta archivos de la sección Releases del repositorio oficial."""
        prefix = f"https://github.com/{self.repository}/releases/download/"
        if not (value or "").startswith(prefix):
            raise ReleaseStorageError("Solo se aceptan archivos publicados en el repositorio oficial de AFCyber.")
        key = value[len(prefix):]
        self.split(key)
        return key

    def _open(self, url, method="GET", data=None, headers=None, timeout=30):
        values = {"Accept": "application/vnd.github+json", "User-Agent": "afcyber-web", "X-GitHub-Api-Version": "2022-11-28"}
        if self.token and urlsplit(url).hostname in {"api.github.com", "uploads.github.com"}:
            values["Authorization"] = "Bearer " + self.token
        values.update(headers or {})
        try:
            return self.opener.open(Request(url, data=data, headers=values, method=method), timeout=timeout)
        except HTTPError as exc:
            messages = {401: "La credencial de GitHub no es válida o caducó.", 403: "La credencial de GitHub no tiene permiso suficiente.", 404: "GitHub no encuentra ese archivo publicado.", 422: "Ya existe una publicación con ese nombre en GitHub."}
            raise ReleaseStorageError(messages.get(exc.code, f"GitHub respondió con el error {exc.code}. Inténtalo de nuevo.")) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise ReleaseStorageError("No se pudo conectar con GitHub. Inténtalo de nuevo.") from exc

    def _api(self, path, method="GET", payload=None):
        body = json.dumps(payload).encode() if payload is not None else None
        with self._open(f"https://api.github.com/repos/{self.repository}{path}", method, body, {"Content-Type": "application/json"}) as response:
            raw = response.read(4 * 1024 * 1024)
        return json.loads(raw) if raw else {}

    def _release(self, tag):
        """Los borradores no se encuentran por etiqueta; hay que recorrer la lista."""
        if self.token:
            for page in range(1, 6):
                items = self._api(f"/releases?per_page=100&page={page}")
                match = next((item for item in items if item.get("tag_name") == tag), None)
                if match or len(items) < 100:
                    if match:
                        return match
                    break
            raise ReleaseStorageError("GitHub no encuentra esa publicación.")
        return self._api(f"/releases/tags/{quote(tag)}")

    def _asset(self, key):
        tag, name = self.split(key)
        asset = next((item for item in self._release(tag).get("assets", []) if item.get("name") == name), None)
        if not asset:
            raise ReleaseStorageError("El instalador no está en la publicación de GitHub.")
        return asset

    def store(self, source, tag, name, mime, digest, notes):
        if not self.token:
            raise ReleaseStorageError("Falta la credencial de GitHub. Publica el archivo en el repositorio oficial y usa «Vincular archivo oficial».")
        tag = f"{tag}-{os.urandom(3).hex()}"
        key = f"{tag}/{name}"
        self.split(key)
        release = self._api("/releases", "POST", {"tag_name": tag, "name": name, "body": notes, "draft": True, "make_latest": "false"})
        try:
            with Path(source).open("rb") as stream:
                url = f"https://uploads.github.com/repos/{self.repository}/releases/{int(release['id'])}/assets?name={quote(name)}"
                with self._open(url, "POST", stream, {"Content-Type": mime, "Content-Length": str(Path(source).stat().st_size)}, timeout=90) as response:
                    asset = json.loads(response.read(1024 * 1024))
            if asset.get("size") != Path(source).stat().st_size or asset.get("digest") not in {None, "sha256:" + digest}:
                raise ReleaseStorageError("GitHub recibió un archivo distinto. No se guardó la versión.")
        except ReleaseStorageError:
            try:
                self._api(f"/releases/{int(release['id'])}", "DELETE")
            except ReleaseStorageError:
                pass
            raise
        Path(source).unlink(missing_ok=True)
        return key

    def fetch(self, key, target):
        """Descarga el archivo público para comprobarlo en el servidor."""
        size = 0
        with self._open(self.url(key), headers={"Accept": "application/octet-stream"}, timeout=60) as response, Path(target).open("xb") as out:
            for block in iter(lambda: response.read(1024 * 1024), b""):
                size += len(block)
                if size > MAX_PACKAGE_BYTES:
                    raise ReleaseStorageError("El archivo supera el tamaño permitido.")
                out.write(block)

    def check(self, key, size, digest):
        asset = self._asset(key)
        if asset.get("state") != "uploaded" or asset.get("size") != size:
            raise ReleaseStorageError("El archivo de GitHub no coincide con el validado.")
        if asset.get("digest") != "sha256:" + digest:
            raise ReleaseStorageError("El SHA-256 de GitHub no coincide con el validado.")

    def set_public(self, key, public):
        """Sin credencial, el archivo ya es público y la web decide si lo ofrece."""
        if self.token:
            release = self._release(self.split(key)[0])
            if bool(release.get("draft")) == public:
                self._api(f"/releases/{int(release['id'])}", "PATCH", {"draft": not public, "make_latest": "false"})

    def downloads(self, key):
        return self._asset(key).get("download_count")


def releases_for(provider, config):
    if provider == "local":
        return LocalReleases(config["PRIVATE_STORAGE_ROOT"])
    if provider == "github":
        return GitHubReleases(config.get("GITHUB_RELEASES_REPO"), config.get("GITHUB_RELEASES_TOKEN", ""))
    raise ReleaseStorageError("Destino de instaladores no admitido.")
