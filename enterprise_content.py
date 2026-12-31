"""Additive documentary relations and immutable legal drafts; no legal publication."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from extensions import db
from models import Manual, Program, utc_now


class ProductManual(db.Model):
    __tablename__ = "enterprise_product_manual"
    product_id = db.Column(db.Integer, db.ForeignKey("program.id"), primary_key=True)
    manual_id = db.Column(db.Integer, db.ForeignKey("manual.id"), primary_key=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)


class LegalDraft(db.Model):
    __tablename__ = "enterprise_legal_draft"
    id = db.Column(db.Integer, primary_key=True)
    slug = db.Column(db.String(180), nullable=False, index=True)
    version = db.Column(db.Integer, nullable=False)
    title = db.Column(db.String(180), nullable=False)
    content = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(30), nullable=False, default="borrador")
    edited_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    __table_args__ = (db.UniqueConstraint("slug", "version", name="uq_enterprise_legal_draft_version"),
        db.CheckConstraint("status IN ('borrador', 'en_revision')", name="ck_enterprise_legal_draft_status"),)


def register_content(app):
    bp = Blueprint("enterprise_content", __name__)

    def admin():
        if not current_user.is_active_admin:
            abort(403)

    @bp.route("/admin/enterprise/legal", methods=["GET", "POST"])
    @login_required
    def legal_drafts():
        admin()
        errors = []
        code = 200
        if request.method == "POST":
            from app import slugify
            title=request.form.get("title", "").strip()
            slug=request.form.get("slug", "").strip()
            content=request.form.get("content", "").strip()
            state=request.form.get("status", "borrador")
            if not title or len(title)>180 or not slug or len(slug)>180 or slugify(slug)!=slug or not content or len(content)>100000:
                errors.append("Indica título, slug válido y contenido (máximo 180, 180 y 100000 caracteres).")
            if state not in {"borrador", "en_revision"}:
                errors.append("No está autorizada la publicación de documentos legales nuevos.")
            if not errors:
                version=(db.session.query(func.max(LegalDraft.version)).filter_by(slug=slug).scalar() or 0)+1
                db.session.add(LegalDraft(slug=slug, version=version, title=title, content=content, status=state, edited_by=current_user.id))
                try:
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
                    errors.append("Otra edición se guardó simultáneamente. Conserva tu texto y vuelve a enviar.")
                    code=409
                else:
                    flash("Nueva versión guardada sin publicación. Requiere aprobación del propietario y revisión jurídica.", "success")
                    return redirect(url_for("enterprise_content.legal_drafts"))
            if errors and code==200:
                code=422
        return render_template("admin/enterprise-legal.html", errors=errors,
            drafts=LegalDraft.query.order_by(LegalDraft.created_at.desc(), LegalDraft.id.desc()).limit(100).all()),code

    @bp.route("/admin/enterprise/documentacion", methods=["GET", "POST"])
    @login_required
    def documentation():
        admin()
        if request.method=="POST":
            product_id=request.form.get("product_id",type=int)
            manual_id=request.form.get("manual_id",type=int)
            db.get_or_404(Program,product_id)
            db.get_or_404(Manual,manual_id)
            if not db.session.get(ProductManual,(product_id,manual_id)):
                db.session.add(ProductManual(product_id=product_id,manual_id=manual_id))
                try:
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
            return redirect(url_for("enterprise_content.documentation"))
        return render_template("admin/enterprise-docs.html",
            programs=Program.query.filter_by(deleted_at=None).order_by(Program.name).all(),
            manuals=Manual.query.filter_by(deleted_at=None).order_by(Manual.title).all(),
            links=ProductManual.query.order_by(ProductManual.product_id,ProductManual.manual_id).all())

    app.register_blueprint(bp)
