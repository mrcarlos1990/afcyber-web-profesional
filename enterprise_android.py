"""Android distribution reconciled from c8e5a63, without importing its migration chain."""
import os
import re
import shutil
import subprocess
import zipfile
import hashlib
from pathlib import Path
from uuid import uuid4
from functools import wraps
from flask import abort, flash, redirect, render_template, request, send_file, url_for, has_request_context
from flask_login import current_user, login_required, logout_user
from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import HTTPException
from werkzeug.utils import secure_filename
from extensions import db
from models import AndroidAppVersion, AdminAuditEvent, DownloadEvent, utc_now
from app import PRIVATE_STORAGE, private_path, form_text, form_int, make_uuid, parse_date, checkbox_value, sha256_file, request_ip_hash, request_user_agent_hash
ANDROID_APK_STORAGE=PRIVATE_STORAGE/"android-apks"/"afcyber-prestamos"


ALLOWED_ANDROID_APK_FILES = {"apk"}

APK_MAX_UPLOAD_MB = int(os.getenv("APK_MAX_UPLOAD_MB", os.getenv("MAX_UPLOAD_MB", "60")))

APK_MAX_UPLOAD_BYTES = APK_MAX_UPLOAD_MB * 1024 * 1024

EXPECTED_ANDROID_SIGNING_CERT_SHA256 = "79070c4f28bd86aa3b1ba3253d8f254a9ec0aa173f41412d0829aa298c429eef"

REQUIRE_APK_SIGNATURE = os.getenv(
    "REQUIRE_APK_SIGNATURE",
    "0" if os.getenv("FLASK_DEBUG", "0").lower() in {"1", "true", "yes", "on"} else "1",
).lower() in {"1", "true", "yes", "on"}

def admin_required(view):
    @wraps(view)
    @login_required
    def wrapped(*args, **kwargs):
        if not current_user.is_active_admin:
            logout_user()
            abort(403)
        return view(*args, **kwargs)
    return wrapped

def apk_signature_info(path):
    apksigner = os.getenv("APKSIGNER_PATH", "").strip() or shutil.which("apksigner")
    if not apksigner:
        return {"available": False, "verified": False, "certificate_sha256": None, "error": "apksigner no disponible"}
    try:
        result = subprocess.run(
            [apksigner, "verify", "--print-certs", str(path)],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"available": False, "verified": False, "certificate_sha256": None, "error": str(exc)}
    output = f"{result.stdout}\n{result.stderr}"
    match = re.search(r"certificate SHA-256 digest:\s*([0-9a-fA-F:]+)", output)
    certificate = match.group(1).replace(":", "").lower() if match else None
    return {
        "available": True,
        "verified": result.returncode == 0 and bool(certificate),
        "certificate_sha256": certificate,
        "error": output.strip()[:1000] if result.returncode != 0 else "",
    }

def save_android_apk_upload(file):
    if not file or not file.filename:
        flash("Selecciona un APK release firmado.", "danger")
        return None
    if "." not in file.filename:
        flash("El APK necesita extensión .apk.", "danger")
        return None
    ext = file.filename.rsplit(".", 1)[1].lower()
    if ext not in ALLOWED_ANDROID_APK_FILES:
        flash("Solo se permiten archivos .apk.", "danger")
        return None
    original_name = secure_filename(file.filename)[:255] or "aplicacion.apk"
    filename = f"afcyber-prestamos-{uuid4().hex}.apk"
    ANDROID_APK_STORAGE.mkdir(parents=True, exist_ok=True)
    target = ANDROID_APK_STORAGE / filename
    digest = hashlib.sha256()
    size = 0
    file.stream.seek(0)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as handle:
        for chunk in iter(lambda: file.stream.read(1024 * 1024), b""):
            size += len(chunk)
            if size > APK_MAX_UPLOAD_BYTES:
                handle.close()
                target.unlink(missing_ok=True)
                flash(f"El APK supera el límite configurado de {APK_MAX_UPLOAD_MB} MB.", "danger")
                return None
            digest.update(chunk)
            handle.write(chunk)
    if size == 0:
        target.unlink(missing_ok=True)
        flash("El APK no puede estar vacío.", "danger")
        return None
    if not zipfile.is_zipfile(target):
        target.unlink(missing_ok=True)
        flash("El archivo .apk no tiene una estructura ZIP/APK válida.", "danger")
        return None
    try:
        with zipfile.ZipFile(target) as archive:
            member_names = set(archive.namelist())
            if "AndroidManifest.xml" not in member_names:
                target.unlink(missing_ok=True)
                flash("El archivo no contiene un AndroidManifest.xml válido de APK.", "danger")
                return None
            if any(Path(name).is_absolute() or ".." in Path(name).parts for name in member_names):
                target.unlink(missing_ok=True)
                flash("El APK contiene rutas internas no permitidas.", "danger")
                return None
    except (OSError, zipfile.BadZipFile):
        target.unlink(missing_ok=True)
        flash("No se pudo leer la estructura interna del APK.", "danger")
        return None
    signature = apk_signature_info(target)
    if signature["available"]:
        if not signature["verified"]:
            target.unlink(missing_ok=True)
            flash("No se pudo verificar la firma del APK con apksigner.", "danger")
            return None
        if signature["certificate_sha256"] != EXPECTED_ANDROID_SIGNING_CERT_SHA256:
            target.unlink(missing_ok=True)
            flash("El certificado de firma Android no coincide con la identidad release esperada.", "danger")
            return None
    else:
        flash("apksigner no está disponible; confirma manualmente que el APK es release firmado antes de publicarlo.", "warning")
    return {
        "relative_path": str(target.relative_to(PRIVATE_STORAGE)).replace("\\", "/"),
        "size": size,
        "sha256": digest.hexdigest(),
        "original_name": original_name,
        "signature_cert_sha256": signature["certificate_sha256"],
        "signature_verified": signature["available"] and signature["verified"],
    }

def current_android_app_version():
    return AndroidAppVersion.query.filter_by(
        app_slug="afcyber-prestamos",
        is_public=True,
        status="publicado",
    ).order_by(AndroidAppVersion.published_on.desc().nullslast(), AndroidAppVersion.uploaded_at.desc()).first()

def android_version_name(value):
    value = (value or "").strip()
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip(".-_")
    return safe[:40] or "1.0.0"

def android_apk_download_name(item):
    return f"AFCyber-Prestamos-Enterprise-v{android_version_name(item.version)}.apk"

def android_min_sdk_label(min_sdk):
    labels = {
        21: "Android 5.0 o superior",
        22: "Android 5.1 o superior",
        23: "Android 6.0 o superior",
        24: "Android 7.0 o superior",
        25: "Android 7.1 o superior",
        26: "Android 8.0 o superior",
        27: "Android 8.1 o superior",
        28: "Android 9 o superior",
        29: "Android 10 o superior",
        30: "Android 11 o superior",
        31: "Android 12 o superior",
        32: "Android 12L o superior",
        33: "Android 13 o superior",
        34: "Android 14 o superior",
        35: "Android 15 o superior",
    }
    return labels.get(min_sdk, f"SDK Android {min_sdk} o superior" if min_sdk else "No especificado")

def android_publishability_error(item):
    if not item.file_path:
        return "La versión no tiene un archivo APK asociado."
    try:
        path = private_path(item.file_path)
    except HTTPException:
        return "La ruta privada del APK no es válida."
    if not path.is_file():
        return "El APK no existe en el almacenamiento privado."
    if REQUIRE_APK_SIGNATURE and not item.signature_verified:
        return "La firma del APK no ha sido validada por apksigner; la versión queda como borrador."
    return None

def publish_android_app_version(item):
    error = android_publishability_error(item)
    if error:
        return False, error
    AndroidAppVersion.query.filter(
        AndroidAppVersion.app_slug == "afcyber-prestamos",
        AndroidAppVersion.id != item.id,
    ).update({"is_public": False, "status": "anterior"})
    item.is_public = True
    item.status = "publicado"
    if not item.published_on:
        item.published_on = utc_now().date()
    return True, None

def log_admin_event(action, item_type, item_id=None, detail=None):
    db.session.add(AdminAuditEvent(
        uuid=make_uuid(),
        actor_id=current_user.id if current_user.is_authenticated else None,
        action=action,
        item_type=item_type,
        item_id=item_id,
        detail=detail,
        ip_hash=request_ip_hash() if has_request_context() else None,
        user_agent_hash=request_user_agent_hash() if has_request_context() else None,
    ))

def application_admin_routes(app):
    @app.route("/admin/applications/afcyber-prestamos", methods=["GET", "POST"])
    @admin_required
    def admin_afcyber_prestamos_app():
        if request.method == "POST":
            version_value = form_text("version", 60)
            if not version_value:
                flash("Indica la versión del APK.", "danger")
                return redirect(url_for("admin_afcyber_prestamos_app"))
            upload = save_android_apk_upload(request.files.get("apk_file"))
            if not upload:
                return redirect(url_for("admin_afcyber_prestamos_app"))
            if AndroidAppVersion.query.filter_by(sha256=upload["sha256"]).first():
                private_path(upload["relative_path"]).unlink(missing_ok=True)
                flash("Ya existe una versión con el mismo SHA-256 del APK.", "danger")
                return redirect(url_for("admin_afcyber_prestamos_app"))
            min_sdk = form_int("min_sdk", "minSdk", default=0, min_value=0, max_value=100)
            if min_sdk is None:
                private_path(upload["relative_path"]).unlink(missing_ok=True)
                return redirect(url_for("admin_afcyber_prestamos_app"))
            item = AndroidAppVersion(
                uuid=make_uuid(),
                app_slug="afcyber-prestamos",
                version=version_value,
                description=form_text("description", 6000),
                release_notes=form_text("release_notes", 8000),
                min_sdk=min_sdk or None,
                file_path=upload["relative_path"],
                original_name=upload["original_name"],
                file_size=upload["size"],
                sha256=upload["sha256"],
                signature_cert_sha256=upload["signature_cert_sha256"],
                signature_verified=upload["signature_verified"],
                status="borrador",
                published_on=parse_date(form_text("published_on", 20)),
            )
            db.session.add(item)
            db.session.flush()
            if checkbox_value("is_public"):
                published, publish_error = publish_android_app_version(item)
                if not published:
                    flash(publish_error, "warning")
            log_admin_event("android_apk_uploaded", "android_app_version", item.id, f"Versión {item.version} cargada.")
            if item.is_public:
                log_admin_event("android_apk_published", "android_app_version", item.id, f"Versión {item.version} publicada.")
            try:
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                private_path(upload["relative_path"]).unlink(missing_ok=True)
                flash("No se pudo guardar la versión; otra operación puede haber publicado una versión al mismo tiempo.", "danger")
                return redirect(url_for("admin_afcyber_prestamos_app"))
            flash("Versión Android cargada correctamente.", "success")
            return redirect(url_for("admin_afcyber_prestamos_app"))
        versions = AndroidAppVersion.query.filter_by(app_slug="afcyber-prestamos").order_by(AndroidAppVersion.uploaded_at.desc()).all()
        return render_template(
            "admin/afcyber_prestamos_app.html",
            versions=versions,
            current_version=current_android_app_version(),
            apk_max_upload_mb=APK_MAX_UPLOAD_MB,
            expected_cert_sha256=EXPECTED_ANDROID_SIGNING_CERT_SHA256,
            apksigner_available=bool(os.getenv("APKSIGNER_PATH", "").strip() or shutil.which("apksigner")),
            min_sdk_label=android_min_sdk_label,
            audit_events=AdminAuditEvent.query.filter_by(item_type="android_app_version").order_by(AdminAuditEvent.created_at.desc()).limit(40).all(),
            require_apk_signature=REQUIRE_APK_SIGNATURE,
        )

    @app.post("/admin/applications/afcyber-prestamos/<int:item_id>")
    @admin_required
    def update_afcyber_prestamos_app_version(item_id):
        item = AndroidAppVersion.query.get_or_404(item_id)
        item.version = form_text("version", 60) or item.version
        item.description = form_text("description", 6000)
        item.release_notes = form_text("release_notes", 8000)
        min_sdk = form_int("min_sdk", "minSdk", default=0, min_value=0, max_value=100)
        if min_sdk is None:
            return redirect(url_for("admin_afcyber_prestamos_app"))
        item.min_sdk = min_sdk or None
        item.published_on = parse_date(form_text("published_on", 20))
        apk_file = request.files.get("apk_file")
        upload = None
        if apk_file and apk_file.filename:
            upload = save_android_apk_upload(apk_file)
            if not upload:
                db.session.rollback()
                return redirect(url_for("admin_afcyber_prestamos_app"))
        if upload:
            duplicate = AndroidAppVersion.query.filter(AndroidAppVersion.sha256 == upload["sha256"], AndroidAppVersion.id != item.id).first()
            if duplicate:
                private_path(upload["relative_path"]).unlink(missing_ok=True)
                db.session.rollback()
                flash("Ya existe otra versión con el mismo SHA-256 del APK.", "danger")
                return redirect(url_for("admin_afcyber_prestamos_app"))
            item.file_path = upload["relative_path"]
            item.original_name = upload["original_name"]
            item.file_size = upload["size"]
            item.sha256 = upload["sha256"]
            item.signature_cert_sha256 = upload["signature_cert_sha256"]
            item.signature_verified = upload["signature_verified"]
            log_admin_event("android_apk_replaced", "android_app_version", item.id, f"Archivo de versión {item.version} reemplazado.")
        if checkbox_value("is_public"):
            published, publish_error = publish_android_app_version(item)
            if published:
                log_admin_event("android_apk_published", "android_app_version", item.id, f"Versión {item.version} publicada.")
            else:
                item.is_public = False
                item.status = "borrador"
                flash(publish_error, "warning")
        else:
            item.is_public = False
            item.status = form_text("status", 40) or "borrador"
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            if upload:
                private_path(upload["relative_path"]).unlink(missing_ok=True)
            flash("No se pudo actualizar la versión; otra operación puede haber publicado una versión al mismo tiempo.", "danger")
            return redirect(url_for("admin_afcyber_prestamos_app"))
        flash("Versión Android actualizada.", "success")
        return redirect(url_for("admin_afcyber_prestamos_app"))

    @app.post("/admin/applications/afcyber-prestamos/<int:item_id>/unpublish")
    @admin_required
    def unpublish_afcyber_prestamos_app_version(item_id):
        item = AndroidAppVersion.query.get_or_404(item_id)
        item.is_public = False
        item.status = "borrador"
        log_admin_event("android_apk_unpublished", "android_app_version", item.id, f"Versión {item.version} despublicada.")
        db.session.commit()
        flash("Versión despublicada. El APK físico se conserva.", "warning")
        return redirect(url_for("admin_afcyber_prestamos_app"))

def register_android(app):
    ANDROID_APK_STORAGE.mkdir(parents=True,exist_ok=True)
    @app.get("/privacidad/afcyber-prestamos")
    def privacy_afcyber_prestamos():
        return render_template(
            "public/privacy_afcyber_prestamos.html",
            page_title="Política de Privacidad | AFCyber Préstamos Enterprise",
            page_description="Política de privacidad de AFCyber Préstamos Enterprise. Información sobre almacenamiento local, seguridad, licenciamiento, cámara QR, Bluetooth, respaldos y eliminación de datos.",
            page_canonical="https://afcybersolutions.com.do/privacidad/afcyber-prestamos",
        )

    @app.get("/eliminar-datos/afcyber-prestamos")
    def delete_data_afcyber_prestamos():
        return render_template(
            "public/delete_data_afcyber_prestamos.html",
            page_title="Eliminación de Datos | AFCyber Préstamos Enterprise",
            page_description="Información e instrucciones para eliminar los datos almacenados localmente por AFCyber Préstamos Enterprise.",
            page_canonical="https://afcybersolutions.com.do/eliminar-datos/afcyber-prestamos",
        )

    @app.get("/productos/afcyber-prestamos")
    def product_afcyber_prestamos():
        version = current_android_app_version()
        return render_template(
            "public/product_afcyber_prestamos.html",
            version=version,
            min_sdk_label=android_min_sdk_label(version.min_sdk) if version else "No especificado",
            expected_cert_sha256=EXPECTED_ANDROID_SIGNING_CERT_SHA256,
            page_title="AFCyber Préstamos Enterprise para Android | AFCyber Solutions",
            page_description="AFCyber Préstamos Enterprise es una solución administrativa para gestionar clientes, préstamos, cuotas, cobros, recibos, caja y reportes desde Android.",
            page_canonical="https://afcybersolutions.com.do/productos/afcyber-prestamos",
        )

    @app.get("/descargar/afcyber-prestamos/android")
    def download_afcyber_prestamos_android():
        item = current_android_app_version()
        if not item or not item.file_path:
            # El enlace antiguo lleva a la versión publicada en el centro de descargas.
            from enterprise_catalog import ProductRelease
            from models import Program
            release = ProductRelease.query.join(Program, Program.id == ProductRelease.product_id).filter(
                Program.slug.in_(("prestamos-enterprise", "afcyber-prestamos-enterprise")), ProductRelease.platform_code == "android",
                ProductRelease.is_current.is_(True), ProductRelease.published.is_(True)).first()
            if release:
                return redirect(url_for("enterprise_downloads.download_current", slug=db.session.get(Program, release.product_id).slug, platform="android"))
            return render_template("public/error.html", code=404, title="APK no disponible", message="AFCyber Préstamos Enterprise todavía no tiene un APK publicado para descarga."), 404
        path = private_path(item.file_path)
        if not path.exists() or not path.is_file():
            return render_template("public/error.html", code=404, title="APK no encontrado", message="El APK no está disponible en el almacenamiento configurado."), 404
        digest = sha256_file(path)
        if digest != item.sha256:
            return render_template("public/error.html", code=409, title="APK retenido", message="La verificación de integridad SHA-256 no coincide. Contacta a soporte."), 409
        item.download_count = (item.download_count or 0) + 1
        item.last_downloaded_at = utc_now()
        db.session.add(DownloadEvent(
            uuid=make_uuid(),
            item_type="android_apk",
            item_id=item.id,
            item_slug=f"{item.app_slug}-{item.version}",
            ip_hash=request_ip_hash(),
            user_agent_hash=request_user_agent_hash(),
        ))
        db.session.commit()
        return send_file(
            path,
            mimetype="application/vnd.android.package-archive",
            as_attachment=True,
            download_name=android_apk_download_name(item),
            conditional=True,
        )
    application_admin_routes(app)
