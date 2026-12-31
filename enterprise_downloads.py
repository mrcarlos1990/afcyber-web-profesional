"""Centro de descargas: versiones por plataforma, publicación, entrega y estadísticas."""
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import time
import unicodedata
import uuid
from datetime import timedelta
from pathlib import Path

from flask import Blueprint, Response, abort, current_app, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from werkzeug.utils import secure_filename

from enterprise_catalog import ProductProfile, ProductRelease, catalog_products, is_public_program, public_product
from extensions import db
from models import DownloadEvent, Manual, Program, User, utc_now
from package_inspection import PLATFORMS, PackageError, inspect_package, is_forbidden_name, sha256_path
from release_storage import MAX_PACKAGE_BYTES, ReleaseStorageError, releases_for

PART_BYTES = 8 * 1024 * 1024
VERSION = re.compile(r"\d+(?:\.\d+){0,3}(?:[-+][A-Za-z0-9.]{1,20})?")
AUTOMATED = re.compile(r"bot|crawl|spider|slurp|monitor|uptime|preview|facebookexternalhit|whatsapp|curl|wget|python|httpie|okhttp|headless|go-http|java/|afcyber-verificacion", re.I)
_verified_files = {}
# Cambia con cada publicación para que el navegador no conserve estilos anteriores.
ASSET_VERSION = hashlib.sha256(b"".join(p.read_bytes() for p in sorted((Path(__file__).parent / "static").glob("*/*.[cj]s*")))).hexdigest()[:10]


# --- Consulta pública --------------------------------------------------------

def device_from(user_agent):
    value = user_agent or ""
    if re.search(r"iPhone|iPad|iPod", value):
        return "ios"
    if "Android" in value:
        return "android"
    if "Windows" in value:
        return "windows"
    return "otro"


def platform_label(platform, architecture):
    if platform == "android":
        return "Android" if architecture == "universal" else "Android " + PLATFORMS[platform]["architectures"][architecture]
    return "Windows " + PLATFORMS[platform]["architectures"][architecture]


def signature_text(release):
    if release.signature_status == "verificada":
        return "Firma de Android comprobada"
    if release.signature_status == "sin_firma":
        return "Sin firma digital de código. Windows puede mostrar un aviso de editor desconocido."
    return release.signature_detail or "Firma sin comprobar"


def current_releases(product_ids):
    if not product_ids:
        return {}
    grouped = {}
    query = ProductRelease.query.filter(ProductRelease.product_id.in_(product_ids), ProductRelease.is_current.is_(True), ProductRelease.published.is_(True))
    for item in query.order_by(ProductRelease.platform_code, ProductRelease.architecture.desc()):
        if release_available(item):
            grouped.setdefault(item.product_id, []).append(item)
    return grouped


def release_available(release):
    if not release.file_path or not release.sha256:
        return False
    if release.provider != "local":
        return True
    try:
        return releases_for("local", current_app.config).path(release.file_path).is_file()
    except ReleaseStorageError:
        return False


def edition(product, release):
    extension = Path(release.original_name or release.file_path).suffix.lstrip(".").upper()
    values = {"slug": product.slug, "platform": release.platform_code}
    if release.architecture not in {"universal", "x64"}:
        values["arquitectura"] = release.architecture
    return {
        "id": release.id, "platform": release.platform_code, "platform_label": PLATFORMS[release.platform_code]["label"],
        "label": release.platform, "architecture": PLATFORMS[release.platform_code]["architectures"][release.architecture],
        "extension": extension, "version": release.version, "date": release.published_on, "size": release.file_size,
        "sha256": release.sha256, "file_name": release.original_name, "min_os": release.min_os, "notes": release.release_notes,
        "signature": signature_text(release), "signature_status": release.signature_status, "package_id": release.package_id,
        "url": url_for("enterprise_downloads.download_current", **values),
    }


def legacy_editions(product, profile=None):
    """Descargas anteriores al control de versiones: archivo único del programa o módulo de Préstamos."""
    result = []
    profile = profile or db.session.get(ProductProfile, product.id)
    if profile and profile.legacy_id == "prestamos-enterprise":
        from app import private_path
        from enterprise_android import android_min_sdk_label, current_android_app_version
        version = current_android_app_version()
        if version and version.file_path and private_path(version.file_path).is_file():
            result.append({"platform": "android", "platform_label": "Android", "label": "Android", "architecture": "Universal", "extension": "APK",
                "version": version.version, "date": version.published_on, "size": version.file_size, "sha256": version.sha256, "file_name": "", "notes": version.release_notes,
                "min_os": android_min_sdk_label(version.min_sdk) if version.min_sdk else "", "signature": "Firma de Android comprobada" if version.signature_verified else "Firma sin comprobar",
                "signature_status": "", "url": url_for("download_afcyber_prestamos_android")})
    if not result and (product.file_path or product.external_url):
        from app import private_path
        if product.external_url or private_path(product.file_path).is_file():
            result.append({"platform": "windows", "platform_label": "Windows", "label": product.operating_system or "Windows", "architecture": product.architecture or "",
                "extension": Path(product.file_path or "programa").suffix.lstrip(".").upper(), "version": product.version, "date": product.updated_on, "size": product.file_size,
                "sha256": product.sha256, "file_name": "", "min_os": "", "notes": "", "signature": "", "signature_status": "", "url": url_for("download_program", slug=product.slug)})
    return result


def product_editions(product):
    items = [edition(product, r) for r in current_releases([product.id]).get(product.id, [])]
    covered = {item["platform"] for item in items}
    return items + [item for item in legacy_editions(product) if item["platform"] not in covered]


def catalogue(device="otro"):
    """Productos públicos con sus ediciones reales; nunca supone que existe un archivo."""
    programs = {p.id: p for p in Program.query.filter_by(deleted_at=None, status="publicado", is_active=True)}
    current = current_releases(list(programs))
    profiles = {p.product_id: p for p in ProductProfile.query.all()}
    result = []
    for source in catalog_products():
        product = programs.get(source.get("program_id"))
        items = []
        if product:
            items = [edition(product, r) for r in current.get(product.id, [])]
            covered = {item["platform"] for item in items}
            items += [item for item in legacy_editions(product, profiles.get(product.id)) if item["platform"] not in covered]
        items.sort(key=lambda item: item["platform"] != device)
        platforms = {item["platform"] for item in items} | {p for p in PLATFORMS if p in (source.get("platform") or "").lower()}
        result.append(dict(source, editions=items, platforms=sorted(platforms), featured=bool(product and product.is_featured)))
    result.sort(key=lambda item: (not item["editions"], not any(e["platform"] == device for e in item["editions"]), not item["featured"], item.get("program_id") or 0, item["name"]))
    return result


SECTORS = [
    ("Tiendas, colmados y ferreterías", "Ventas en mostrador, inventario, cobros y cierre de caja en una computadora.", "multinegocios"),
    ("Negocios que venden desde el teléfono", "Facturas, inventario y clientes en un teléfono o tableta Android.", "facturacion-inventario"),
    ("Prestamistas y cobradores", "Clientes, cuotas, cobros y recibos de cada préstamo.", "prestamos-enterprise"),
    ("Mantenimiento de equipos", "Órdenes de trabajo, activos y firmas del técnico y del cliente.", "cmms-empresarial"),
]


def visible_screens():
    """Capturas de todos los productos en una sola consulta."""
    from enterprise_media import ProductImage
    result = {}
    for image in ProductImage.query.filter_by(visible=True).order_by(ProductImage.is_cover.desc(), ProductImage.position, ProductImage.id):
        result.setdefault(image.product_id, []).append({"record": image, "landscape": image.width > image.height})
    return result


def product_screens(product_id):
    return visible_screens().get(product_id, [])


def home_context():
    products = catalogue(device_from(request.headers.get("User-Agent")))
    screens = visible_screens()
    for item in products:
        item["screens"] = screens.get(item.get("program_id"), [])
    products.sort(key=lambda item: (not item["featured"], item.get("program_id") or 0))
    known = {item["id"]: item for item in products}
    return {"products": products, "sectors": [{"name": n, "text": t, "product": known[key]} for n, t, key in SECTORS if key in known]}


def search(items, query):
    from assistant import normalize
    words = normalize(query).split()
    if not words:
        return items
    def text(item):
        fields = [item["name"], item.get("description", ""), item.get("category", ""), item.get("recommended_business", "")]
        return normalize(" ".join(fields + item.get("features", []) + item.get("keywords", []) + item.get("benefits", [])))
    return [item for item in items if all(word in text(item) for word in words)]


def downloads_page(section):
    from assistant import normalize
    from app import private_path
    query = request.args.get("q", "").strip()[:120]
    platform = request.args.get("plataforma", "")
    if platform not in PLATFORMS:
        platform = ""
    device = device_from(request.headers.get("User-Agent"))
    products = search(catalogue(device), query) if section != "manuales" else []
    if platform:
        products = [p for p in products if platform in p["platforms"]]
        for item in products:
            item["editions"] = [e for e in item["editions"] if e["platform"] == platform]
    manuals = []
    if section != "programas" and not platform:
        for item in Manual.query.filter_by(is_active=True, status="publicado", deleted_at=None).order_by(Manual.title):
            if (item.external_url or item.file_path and private_path(item.file_path).is_file()) and all(
                    word in normalize(" ".join([item.title, item.description or "", item.related_item or "", item.category or ""])) for word in normalize(query).split()):
                manuals.append(item)
    ready = [p for p in products if p["editions"]]
    pending = [p for p in products if not p["editions"]] if section != "programas" else []
    return render_template("public/downloads.html", section=section, query=query, platform=platform, device=device, ready=ready, pending=pending, manuals=manuals,
        page_title="Descargas para Android y Windows | AFCyber Solutions",
        page_description="Descarga los programas de AFCyber Solutions para Android y Windows desde su página oficial, con versión, tamaño y código SHA-256.",
        page_canonical=site_base() + url_for("downloads"), page_robots="noindex, follow" if query else None)


def site_base():
    return os.getenv("BASE_URL", request.url_root).rstrip("/")


# --- Entrega -----------------------------------------------------------------

def countable():
    if request.method != "GET" or AUTOMATED.search(request.headers.get("User-Agent", "") or "bot") or request.headers.get("Purpose") == "prefetch":
        return False
    if current_user.is_authenticated:
        return False
    match = re.match(r"bytes=(\d+)-", request.headers.get("Range", ""))
    return not match or match.group(1) == "0"


def record(release, slug, outcome, ip_hash, agent_hash):
    """Una persona que reintenta o reanuda cuenta una sola vez."""
    window = timedelta(minutes=30) if outcome == "solicitud" else timedelta(hours=12)
    duplicate = DownloadEvent.query.filter(DownloadEvent.item_type == "enterprise_release", DownloadEvent.item_id == release.id, DownloadEvent.outcome == outcome,
        DownloadEvent.ip_hash == ip_hash, DownloadEvent.user_agent_hash == agent_hash, DownloadEvent.created_at >= utc_now() - window).first()
    if not duplicate:
        db.session.add(DownloadEvent(uuid=str(uuid.uuid4()), item_type="enterprise_release", item_id=release.id, item_slug=slug, outcome=outcome, ip_hash=ip_hash, user_agent_hash=agent_hash))
        db.session.commit()


def verified_local(path, digest):
    """Comprueba el SHA-256 una vez por archivo y lo repite si cambia en disco."""
    stat = path.stat()
    mark = (stat.st_mtime_ns, stat.st_size, digest)
    if _verified_files.get(str(path)) != mark:
        if sha256_path(path) != digest:
            return False
        _verified_files[str(path)] = mark
    return True


def serve_release(release, product):
    from app import request_ip_hash, request_user_agent_hash
    ip_hash, agent_hash = request_ip_hash(), request_user_agent_hash()
    count = countable()
    try:
        store = releases_for(release.provider, current_app.config)
        if release.provider == "github":
            target = store.url(release.file_path)
            if count:
                record(release, product.slug, "solicitud", ip_hash, agent_hash)
            response = redirect(target, 302)
            response.headers.update({"Cache-Control": "no-store", "X-Robots-Tag": "noindex"})
            return response
        path = store.path(release.file_path)
    except ReleaseStorageError:
        abort(404)
    if not path.is_file():
        abort(404)
    if not verified_local(path, release.sha256):
        current_app.logger.error("release_integrity_failed id=%s", release.id)
        abort(409, description="El archivo no superó la comprobación de integridad y quedó retenido. Avísanos para enviarte el correcto.")
    if count:
        record(release, product.slug, "solicitud", ip_hash, agent_hash)
    response = send_file(path, mimetype=release.mime_type or "application/octet-stream", as_attachment=True, download_name=release.original_name or path.name, conditional=True, etag=release.sha256)
    response.headers.update({"Cache-Control": "private, no-cache", "X-Robots-Tag": "noindex"})
    ends = response.status_code == 200 or response.content_range is not None and response.content_range.stop == release.file_size
    human = request.method == "GET" and not current_user.is_authenticated and not AUTOMATED.search(request.headers.get("User-Agent", "") or "bot")
    if ends and human and response.status_code in {200, 206}:
        response.response = confirm_transfer(response.response, response.content_length, current_app._get_current_object(), release.id, product.slug, ip_hash, agent_hash)
    return response


def confirm_transfer(body, expected, app, release_id, slug, ip_hash, agent_hash):
    """Registra la transferencia solo cuando se entregó el último byte."""
    sent = 0
    try:
        for block in body:
            sent += len(block)
            yield block
    finally:
        close = getattr(body, "close", None)
        if close:
            close()
    if sent == expected:
        with app.app_context():
            try:
                record(db.session.get(ProductRelease, release_id), slug, "transferencia", ip_hash, agent_hash)
            except Exception:
                db.session.rollback()
                app.logger.warning("transfer_record_failed")


# --- Carga y publicación -----------------------------------------------------

def staging_root():
    return Path(current_app.config["PRIVATE_STORAGE_ROOT"]) / "release-staging"


def staging(token):
    if not re.fullmatch(r"[0-9a-f]{32}", token or ""):
        abort(404)
    folder = staging_root() / token
    try:
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        abort(404)
    if meta["user"] != current_user.id:
        abort(404)
    return folder, meta


def clean_staging():
    root = staging_root()
    if root.is_dir():
        for folder in root.iterdir():
            if re.fullmatch(r"[0-9a-f]{32}", folder.name) and folder.stat().st_mtime < time.time() - 86400:
                shutil.rmtree(folder, ignore_errors=True)


def release_request(form):
    """Valida los datos escritos por la persona administradora."""
    product = db.session.get(Program, form.get("product_id", type=int) or 0)
    if product is None or product.deleted_at:
        raise PackageError("Elige un producto del catálogo.")
    profile = db.session.get(ProductProfile, product.id)
    if (profile and profile.is_internal) or is_forbidden_name(product.name):
        raise PackageError("Este producto es interno y no se distribuye.")
    platform, architecture = form.get("platform", ""), form.get("architecture", "")
    if platform not in PLATFORMS or architecture not in PLATFORMS[platform]["architectures"]:
        raise PackageError("Elige la plataforma y una arquitectura compatible.")
    version = form.get("version", "").strip()
    if len(version) > 40 or not VERSION.fullmatch(version):
        raise PackageError("Escribe la versión con números, por ejemplo 1.2.0.")
    notes = form.get("release_notes", "").strip()
    if len(notes) > 12000:
        raise PackageError("Las novedades admiten hasta 12 000 caracteres.")
    existing = ProductRelease.query.filter_by(product_id=product.id, version=version, platform=platform_label(platform, architecture)).first()
    if existing and (existing.status != "borrador" or existing.published or existing.published_at):
        raise PackageError(f"La versión {version} para {existing.platform} ya se publicó. Usa un número de versión nuevo.")
    return product, platform, architecture, version, notes, existing


def public_name(product, platform, architecture, version, extension):
    name = unicodedata.normalize("NFKD", product.name).encode("ascii", "ignore").decode()
    base = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-")[:90] or "AFCyber"
    suffix = PLATFORMS[platform]["label"] + ("" if architecture == "universal" else "-" + architecture)
    return secure_filename(f"{base}-{version}-{suffix}.{extension}")


def register_package(path, filename, details, provider=None, key=None):
    """Valida el paquete y crea o reemplaza un borrador. Nunca toca la versión publicada."""
    product, platform, architecture, version, notes, existing = details
    info = inspect_package(path, filename, platform, version)
    digest, size = sha256_path(path), Path(path).stat().st_size
    same = ProductRelease.query.filter(ProductRelease.sha256 == digest, ProductRelease.id != (existing.id if existing else 0)).first()
    if same:
        raise PackageError(f"Este mismo archivo ya está registrado como versión {same.version} para {same.platform}.")
    if platform == "android":
        others = ProductRelease.query.filter(ProductRelease.platform_code == "android", ProductRelease.package_id.isnot(None))
        for item in others.filter(ProductRelease.product_id == product.id, ProductRelease.published_at.isnot(None)):
            if item.package_id != info["package_id"] or item.signer_sha256 != info["signer_sha256"]:
                raise PackageError("El APK usa otro identificador o certificado que las versiones publicadas. Los clientes no podrían actualizar.")
        if others.filter(ProductRelease.package_id == info["package_id"], ProductRelease.product_id != product.id).first():
            raise PackageError("Ese APK pertenece a otro producto del catálogo.")
        current = ProductRelease.query.filter_by(product_id=product.id, platform_code=platform, architecture=architecture, is_current=True).first()
        if current and current.version_code and info["version_code"] and info["version_code"] <= current.version_code:
            info["warnings"].append("Su número interno no es mayor que el de la versión publicada: Android no lo instalará como actualización.")
    name = public_name(product, platform, architecture, version, info["extension"])
    if provider is None:
        provider = current_app.config["RELEASE_STORAGE_PROVIDER"]
        tag = re.sub(r"[^A-Za-z0-9._-]+", "-", f"{product.slug[:60]}-{version}-{platform}-{architecture}")
        key = releases_for(provider, current_app.config).store(path, tag, name, info["mime_type"], digest, f"{product.name} {version} para {platform_label(platform, architecture)}\n\nSHA-256: {digest}")
    else:
        name = key.rsplit("/", 1)[-1]
    release = existing or ProductRelease(product_id=product.id, version=version, platform=platform_label(platform, architecture))
    for field, value in dict(platform_code=platform, architecture=architecture, status="borrador", published=False, is_current=False, provider=provider, file_path=key,
            sha256=digest, file_size=size, original_name=name, mime_type=info["mime_type"], package_id=info["package_id"] or None, version_code=info["version_code"],
            min_os=info["min_os"] or None, signature_status=info["signature_status"], signature_detail=info["signature_detail"], signer_sha256=info["signer_sha256"],
            signer_name=info["signer_name"] or None, warnings=json.dumps(info["warnings"], ensure_ascii=False), release_notes=notes, uploaded_by=current_user.id).items():
        setattr(release, field, value)
    db.session.add(release)
    db.session.commit()
    return release


def publish_release(release):
    """Cambia la versión estable de una plataforma sin afectar a las demás."""
    if not release.platform_code or not release.file_path or not release.sha256:
        raise PackageError("Esta versión no tiene un instalador validado.")
    product = db.session.execute(select(Program).where(Program.id == release.product_id).with_for_update()).scalar_one()
    if not is_public_program(product):
        raise PackageError("Publica primero la ficha del producto en el catálogo.")
    store = releases_for(release.provider, current_app.config)
    store.check(release.file_path, release.file_size, release.sha256)
    previous = ProductRelease.query.filter(ProductRelease.product_id == release.product_id, ProductRelease.platform_code == release.platform_code,
        ProductRelease.architecture == release.architecture, ProductRelease.is_current.is_(True), ProductRelease.id != release.id).first()
    if previous:
        previous.is_current, previous.published, previous.status = False, False, "anterior"
        db.session.flush()
    release.is_current, release.published, release.status, release.retired_at = True, True, "publicado", None
    release.published_at, release.published_by = utc_now(), current_user.id
    release.published_on = release.published_on or utc_now().date()
    store.set_public(release.file_path, True)
    db.session.commit()
    if previous:
        hide_file(previous)
    return previous


def hide_file(release):
    try:
        store = releases_for(release.provider, current_app.config)
        store.set_public(release.file_path, False)
        if release.provider == "github" and not store.token:
            flash(f"La web ya no ofrece la versión {release.version}, pero su archivo sigue accesible en GitHub. Pásalo a borrador allí para cerrarlo del todo.", "warning")
    except ReleaseStorageError as exc:
        flash(f"La web ya no ofrece la versión {release.version}. No se pudo ocultar su archivo: {exc}", "warning")


def usage(days):
    since = utc_now() - timedelta(days=days)
    rows = db.session.query(Program.name, ProductRelease.platform, ProductRelease.version, DownloadEvent.outcome, func.count(DownloadEvent.id)).select_from(DownloadEvent).join(
        ProductRelease, ProductRelease.id == DownloadEvent.item_id).join(Program, Program.id == ProductRelease.product_id).filter(
        DownloadEvent.item_type == "enterprise_release", DownloadEvent.created_at >= since).group_by(Program.name, ProductRelease.platform, ProductRelease.version, DownloadEvent.outcome)
    table = {}
    for name, platform, version, outcome, total in rows:
        row = table.setdefault((name, platform, version), {"solicitud": 0, "transferencia": 0})
        row["transferencia" if outcome == "transferencia" else "solicitud"] += total
    return [dict(product=k[0], platform=k[1], version=k[2], **v) for k, v in sorted(table.items())]


def register_downloads(app):
    default = "github" if os.getenv("GITHUB_RELEASES_TOKEN", "").strip() else "local"
    app.config["RELEASE_STORAGE_PROVIDER"] = os.getenv("RELEASE_STORAGE_PROVIDER", default)
    app.config["GITHUB_RELEASES_REPO"] = os.getenv("GITHUB_RELEASES_REPO", "mrcarlos1990/afcyber-web-profesional")
    app.config["GITHUB_RELEASES_TOKEN"] = os.getenv("GITHUB_RELEASES_TOKEN", "").strip()
    bp = Blueprint("enterprise_downloads", __name__)

    @app.context_processor
    def download_context():
        return {"release_platforms": PLATFORMS, "product_editions": product_editions, "product_screens": product_screens, "asset_version": ASSET_VERSION}

    @bp.get("/descargar/<slug>/<platform>")
    def download_current(slug, platform):
        if platform not in PLATFORMS:
            abort(404)
        product, _ = public_product(slug)
        query = ProductRelease.query.filter_by(product_id=product.id, platform_code=platform, is_current=True, published=True)
        architecture = request.args.get("arquitectura", "")
        if architecture:
            query = query.filter_by(architecture=architecture)
        release = query.order_by(ProductRelease.architecture.desc()).first()
        if release is None:
            other = next((e for e in legacy_editions(product) if e["platform"] == platform), None)
            if other:
                return redirect(other["url"])
            return render_template("public/error.html", code=404, title="Descarga no disponible", message=f"{product.name} no tiene ahora un instalador público para {PLATFORMS[platform]['label']}. Consúltanos y te confirmamos la disponibilidad.",
                action_url=url_for("program_detail", slug=product.slug), action_text="Ver el producto"), 404
        return serve_release(release, product)

    @bp.get("/programas/<slug>/qr.svg")
    def product_qr(slug):
        import qrcode
        from qrcode.image.svg import SvgPathImage
        product, _ = public_product(slug)
        code = qrcode.QRCode(border=2, box_size=10)
        code.add_data(site_base() + url_for("program_detail", slug=product.slug))
        output = io.BytesIO()
        code.make_image(image_factory=SvgPathImage).save(output)
        return Response(output.getvalue(), mimetype="image/svg+xml", headers={"Cache-Control": "public, max-age=3600"})

    def failure(message, status=422):
        db.session.rollback()
        return jsonify(error=str(message)), status

    @bp.post("/admin/downloads/carga")
    @login_required
    def upload_start():
        try:
            details = release_request(request.form)
            filename, size = request.form.get("filename", "")[:200], request.form.get("size", type=int) or 0
            if Path(filename).suffix.lower().lstrip(".") not in PLATFORMS[details[1]]["extensions"]:
                raise PackageError("La extensión del archivo no corresponde a la plataforma elegida.")
            if is_forbidden_name(filename):
                raise PackageError("El nombre corresponde a una herramienta interna o a una compilación de prueba. No se puede distribuir.")
            if not 64 <= size <= MAX_PACKAGE_BYTES:
                raise PackageError(f"El archivo debe ocupar como máximo {MAX_PACKAGE_BYTES // 1048576} MB.")
        except PackageError as exc:
            return failure(exc)
        clean_staging()
        token = secrets.token_hex(16)
        folder = staging_root() / token
        folder.mkdir(parents=True)
        fields = {k: request.form.get(k, "") for k in ("product_id", "platform", "architecture", "version", "release_notes")}
        (folder / "meta.json").write_text(json.dumps({"user": current_user.id, "filename": filename, "size": size, "fields": fields}), encoding="utf-8")
        (folder / "package").touch()
        return jsonify(token=token, part=PART_BYTES, received=0), 201

    @bp.post("/admin/downloads/carga/<token>/parte")
    @login_required
    def upload_part(token):
        folder, meta = staging(token)
        target, part = folder / "package", request.files.get("part")
        received = target.stat().st_size
        if part is None or request.form.get("offset", type=int) != received:
            return jsonify(error="Se reanudará desde el último fragmento recibido.", received=received), 409
        data = part.read(PART_BYTES + 1)
        if not data or len(data) > PART_BYTES or received + len(data) > meta["size"]:
            return failure("El fragmento recibido no es válido.")
        with target.open("ab") as handle:
            handle.write(data)
        return jsonify(received=received + len(data))

    @bp.post("/admin/downloads/carga/<token>/finalizar")
    @login_required
    def upload_finish(token):
        folder, meta = staging(token)
        package = folder / "package"
        received = package.stat().st_size
        if received != meta["size"]:
            return jsonify(error="La carga está incompleta.", received=received), 409
        from werkzeug.datastructures import MultiDict
        try:
            release = register_package(package, meta["filename"], release_request(MultiDict(meta["fields"])))
        except (PackageError, ReleaseStorageError) as exc:
            shutil.rmtree(folder, ignore_errors=True)
            return failure(exc)
        except IntegrityError:
            shutil.rmtree(folder, ignore_errors=True)
            return failure("Otra persona registró esa versión al mismo tiempo. Recarga la página.", 409)
        shutil.rmtree(folder, ignore_errors=True)
        return jsonify(url=url_for("enterprise_downloads.release_detail", identifier=release.id)), 201

    @bp.post("/admin/downloads/vincular")
    @login_required
    def link_official():
        """Registra un archivo que ya está en GitHub Releases del repositorio oficial."""
        folder = staging_root() / secrets.token_hex(16)
        try:
            details = release_request(request.form)
            store = releases_for("github", current_app.config)
            key = store.key_from_url(request.form.get("official_url", "").strip())
            folder.mkdir(parents=True)
            store.fetch(key, folder / "package")
            release = register_package(folder / "package", key.rsplit("/", 1)[-1], details, provider="github", key=key)
        except (PackageError, ReleaseStorageError) as exc:
            db.session.rollback()
            flash(str(exc), "danger")
            return redirect(url_for("admin_downloads") + "#vincular")
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        flash("Archivo oficial validado. Revisa los datos antes de publicarlo.", "success")
        return redirect(url_for("enterprise_downloads.release_detail", identifier=release.id))

    @bp.get("/admin/downloads/version/<int:identifier>")
    @login_required
    def release_detail(identifier):
        release = db.get_or_404(ProductRelease, identifier)
        product = db.get_or_404(Program, release.product_id)
        people = {u.id: u.name for u in User.query.filter(User.id.in_([i for i in (release.uploaded_by, release.published_by) if i]))}
        current = ProductRelease.query.filter_by(product_id=product.id, platform_code=release.platform_code, architecture=release.architecture, is_current=True).first()
        return render_template("admin/release.html", release=release, product=product, people=people, current=current, warnings=json.loads(release.warnings or "[]"),
            signature=signature_text(release), product_public=is_public_program(product), available=release_available(release))

    @bp.post("/admin/downloads/version/<int:identifier>/<action>")
    @login_required
    def release_action(identifier, action):
        release = db.get_or_404(ProductRelease, identifier)
        back = redirect(url_for("enterprise_downloads.release_detail", identifier=release.id))
        try:
            if action == "publicar":
                if request.form.get("verified") != "on":
                    raise PackageError("Confirma que es el paquete final y que revisaste sus datos.")
                previous = publish_release(release)
                flash(f"Versión {release.version} publicada para {release.platform}." + (f" La {previous.version} queda guardada por si necesitas volver a ella." if previous else ""), "success")
            elif action == "retirar":
                if request.form.get("confirm") != "on":
                    raise PackageError("Confirma que quieres retirar la versión.")
                release.is_current, release.published, release.status, release.retired_at = False, False, "retirado", utc_now()
                db.session.commit()
                hide_file(release)
                flash(f"Versión {release.version} retirada. El archivo se conserva para poder restaurarla.", "success")
            elif action == "comprobar":
                releases_for(release.provider, current_app.config).check(release.file_path, release.file_size, release.sha256)
                flash("El archivo guardado coincide con su SHA-256.", "success")
            elif action == "notas":
                notes = request.form.get("release_notes", "").strip()
                if len(notes) > 12000:
                    raise PackageError("Las novedades admiten hasta 12 000 caracteres.")
                release.release_notes = notes
                db.session.commit()
                flash("Novedades guardadas.", "success")
            else:
                abort(404)
        except (PackageError, ReleaseStorageError) as exc:
            db.session.rollback()
            flash(str(exc), "danger")
        except IntegrityError:
            db.session.rollback()
            flash("Otra persona publicó una versión al mismo tiempo. Revisa cuál quedó activa.", "danger")
        return back

    @bp.get("/admin/downloads/estadisticas")
    @login_required
    def statistics():
        days = request.args.get("dias", 30, type=int)
        if days not in {7, 30, 90, 365}:
            days = 30
        external, notice = [], ""
        if request.args.get("github") == "1":
            for item in ProductRelease.query.filter_by(provider="github", is_current=True):
                try:
                    external.append((db.session.get(Program, item.product_id).name, item.platform, item.version, releases_for("github", current_app.config).downloads(item.file_path)))
                except ReleaseStorageError as exc:
                    notice = str(exc)
        return render_template("admin/download-stats.html", rows=usage(days), days=days, external=external, notice=notice)

    app.register_blueprint(bp)


def admin_context():
    programs = Program.query.filter_by(deleted_at=None).order_by(Program.name).all()
    releases = {}
    for item in ProductRelease.query.filter(ProductRelease.platform_code.isnot(None)).order_by(ProductRelease.id.desc()):
        releases.setdefault(item.product_id, []).append(item)
    return {"programs": programs, "releases": releases, "storage": current_app.config["RELEASE_STORAGE_PROVIDER"], "max_mb": MAX_PACKAGE_BYTES // 1048576,
        "repository": current_app.config["GITHUB_RELEASES_REPO"], "forbidden": {p.id for p in programs if is_forbidden_name(p.name)}}
