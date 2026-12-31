"""Persistent gallery metadata. Files are immutable; hide keeps originals for recovery."""
import hashlib
import io
import secrets
from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from extensions import db
from models import Program, utc_now
from enterprise_storage import StorageError, optimize_image, storage_for
from release_storage import keep_copy, restore_copy


class ProductImage(db.Model):
    __tablename__ = "enterprise_product_image"
    id = db.Column(db.String(32), primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("program.id"), nullable=False, index=True)
    provider = db.Column(db.String(20), nullable=False)
    bucket = db.Column(db.String(100), nullable=False, default="product-images", server_default="product-images")
    object_key = db.Column(db.String(255), nullable=False, unique=True)
    sha256 = db.Column(db.String(64), nullable=False)
    byte_size = db.Column(db.Integer, nullable=False)
    width = db.Column(db.Integer, nullable=False)
    height = db.Column(db.Integer, nullable=False)
    title = db.Column(db.String(180), nullable=False)
    description = db.Column(db.String(1000), nullable=False, default="")
    alt = db.Column(db.String(300), nullable=False)
    position = db.Column(db.Integer, nullable=False, default=0)
    visible = db.Column(db.Boolean, nullable=False, default=False)
    is_cover = db.Column(db.Boolean, nullable=False, default=False)
    uploaded_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    __table_args__ = (db.CheckConstraint("provider IN ('local', 'supabase', 'static')", name="ck_enterprise_image_provider"),)


def image_source(record):
    """Las capturas incluidas en el sitio se sirven directamente y admiten caché."""
    if record.provider == "static":
        return url_for("static", filename="images/productos/" + record.object_key)
    return url_for("enterprise_media.image", image_id=record.id)


def register_media(app):
    import os
    app.config["ENTERPRISE_STORAGE_PROVIDER"] = os.getenv("ENTERPRISE_STORAGE_PROVIDER", "local")
    app.config["SUPABASE_STORAGE_BUCKET"] = os.getenv("SUPABASE_STORAGE_BUCKET", "product-images")
    app.config["SUPABASE_STORAGE_URL"] = os.getenv("SUPABASE_STORAGE_URL", "")
    app.config["SUPABASE_STORAGE_BACKEND_KEY"] = os.getenv("SUPABASE_STORAGE_BACKEND_KEY", "")
    bp = Blueprint("enterprise_media", __name__)
    app.jinja_env.globals["image_source"] = image_source

    def admin():
        if not current_user.is_active_admin:
            abort(403)

    @bp.get("/suite/imagen/<image_id>")
    def image(image_id):
        record = db.get_or_404(ProductImage, image_id)
        product = db.get_or_404(Program, record.product_id)
        from enterprise_catalog import is_public_program
        from enterprise_security import can
        public = record.visible and is_public_program(product)
        if not public and not can("catalog.write"):
            abort(404)
        if record.provider == "static" and public:
            return redirect(url_for("static", filename="images/productos/" + record.object_key), 302)
        try:
            if record.provider == "local":
                root = current_app.config["PRIVATE_STORAGE_ROOT"]
                restore_copy(root, storage_for("local", current_app.config).path(record.object_key))
            data = storage_for(record.provider, dict(current_app.config,SUPABASE_STORAGE_BUCKET=record.bucket)).get(record.object_key)
        except StorageError:
            abort(503)
        if hashlib.sha256(data).hexdigest() != record.sha256:
            abort(409)
        response = send_file(io.BytesIO(data), mimetype="image/webp", conditional=True, etag=record.sha256)
        # No shared cache: revoking publication must also revoke subsequent requests.
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @bp.route("/admin/enterprise/productos/<int:product_id>/galeria", methods=["GET", "POST"])
    @login_required
    def gallery(product_id):
        admin()
        product = db.get_or_404(Program, product_id)
        errors = []
        if request.method == "POST":
            title = request.form.get("title", "").strip()
            alt = request.form.get("alt", "").strip()
            description = request.form.get("description", "").strip()
            files = [f for f in request.files.getlist("images") if f.filename]
            if not title or len(title) > 180 or not alt or len(alt) > 300 or len(description) > 1000:
                errors.append("Título y texto alternativo son obligatorios (máximo 180 y 300 caracteres); descripción de hasta 1000.")
            if not 1 <= len(files) <= 8 or request.form.get("authentic") != "on":
                errors.append("Selecciona de 1 a 8 capturas auténticas y confirma que tienes autorización para publicarlas.")
            if not errors:
                prepared = []
                try:
                    for upload in files:
                        prepared.append(optimize_image(upload))
                    provider = current_app.config["ENTERPRISE_STORAGE_PROVIDER"]
                    store = storage_for(provider, current_app.config)
                    for data, width, height in prepared:
                        identifier = secrets.token_hex(16)
                        key = str(product.id) + "/" + identifier + ".webp"
                        store.put(key, data)
                        if provider == "local":
                            keep_copy(current_app.config["PRIVATE_STORAGE_ROOT"], store.path(key))
                        db.session.add(ProductImage(id=identifier, product_id=product.id, provider=provider, bucket=current_app.config["SUPABASE_STORAGE_BUCKET"], object_key=key,
                            sha256=hashlib.sha256(data).hexdigest(), byte_size=len(data), width=width, height=height,
                            title=title, description=description, alt=alt, uploaded_by=current_user.id))
                    db.session.commit()
                except (StorageError, OSError):
                    db.session.rollback()
                    errors.append("No se guardó la galería. Comprueba el archivo y el proveedor. Las capturas nuevas no se publican automáticamente.")
                    current_app.logger.warning("enterprise_gallery_upload_failed")
                else:
                    flash("Capturas guardadas como ocultas. Revisa cada una antes de publicarla.", "success")
                    return redirect(url_for("enterprise_media.gallery", product_id=product.id))
        return render_template("admin/enterprise-gallery.html", product=product, errors=errors,
            images=ProductImage.query.filter_by(product_id=product.id).order_by(ProductImage.position, ProductImage.id).all()), (422 if errors else 200)

    @bp.post("/admin/enterprise/imagenes/<image_id>")
    @login_required
    def update_image(image_id):
        admin()
        record = db.get_or_404(ProductImage, image_id)
        title = request.form.get("title", "").strip()
        alt = request.form.get("alt", "").strip()
        description = request.form.get("description", "").strip()
        position = request.form.get("position", type=int)
        if not title or len(title)>180 or not alt or len(alt)>300 or len(description)>1000 or position is None or not 0 <= position <= 100000:
            abort(422)
        record.title, record.alt, record.description, record.position = title, alt, description, position
        record.visible = request.form.get("visible") == "on"
        record.is_cover = request.form.get("is_cover") == "on"
        if record.is_cover:
            ProductImage.query.filter(ProductImage.product_id==record.product_id, ProductImage.id!=record.id).update({ProductImage.is_cover:False})
        db.session.commit()
        return redirect(url_for("enterprise_media.gallery", product_id=record.product_id))

    @app.context_processor
    def gallery_context():
        def images_for(product_id):
            return ProductImage.query.filter_by(product_id=product_id, visible=True).order_by(ProductImage.is_cover.desc(), ProductImage.position, ProductImage.id).all()
        return {"enterprise_images_for": images_for}

    app.register_blueprint(bp)
