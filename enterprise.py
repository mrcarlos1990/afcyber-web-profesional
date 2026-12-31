"""Enterprise presentation built on the existing public catalog and Manual model."""
from flask import Blueprint, render_template, request, url_for
from sqlalchemy import or_
from assistant import products
from models import Manual, Program
from enterprise_content import ProductManual
from enterprise_catalog import ProductProfile,profile_input
from extensions import db
from flask import abort, flash, redirect
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError
import uuid


def register_enterprise(app):
    bp = Blueprint("enterprise", __name__)

    @bp.get("/suite")
    def suite():
        items = products()
        category = request.args.get("categoria", "")[:120]
        query = request.args.get("q", "").strip()[:160]
        categories = sorted({p.get("category", "") for p in items if p.get("category")})
        if category:
            items = [p for p in items if p.get("category") == category]
        if query:
            from assistant import normalize
            term = normalize(query)
            items = [p for p in items if term in normalize(p["name"] + " " + p.get("description", ""))]
        return render_template("public/enterprise-suite.html", items=items,
                               categories=categories, query=query, category=category,
                               page_title="AFCyber Enterprise Software Suite | AFCyber Solutions")

    @bp.get("/documentacion")
    def documentation():
        query = request.args.get("q", "").strip()[:160]
        category = request.args.get("categoria", "").strip()[:120]
        product_id = request.args.get("producto", type=int)
        page = min(10000, max(1, request.args.get("pagina", 1, type=int)))
        if product_id is not None and not 1 <= product_id <= 2147483647:
            abort(400)
        public = Manual.query.filter_by(status="publicado", is_active=True, deleted_at=None)
        categories = [v[0] for v in public.with_entities(Manual.category).distinct().order_by(Manual.category) if v[0]]
        if product_id:
            public = public.join(ProductManual, ProductManual.manual_id == Manual.id).filter(ProductManual.product_id == product_id)
        if query:
            # Escape SQL wildcard characters; user input is bound by SQLAlchemy.
            term = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            public = public.filter(or_(Manual.title.ilike(term, escape="\\"), Manual.description.ilike(term, escape="\\")))
        if category:
            public = public.filter(Manual.category == category)
        pagination = public.order_by(Manual.updated_at.desc(), Manual.id.desc()).paginate(page=max(1, page), per_page=12, error_out=False)
        return render_template("public/enterprise-docs.html", pagination=pagination,
                               query=query, category=category, categories=categories, product_id=product_id,
                               programs=Program.query.filter_by(is_active=True,status="publicado",deleted_at=None).order_by(Program.name).all(),
                               page_title="Centro de documentación | AFCyber Solutions")

    @bp.get("/documentacion/ver/<slug>")
    def preview_manual(slug):
        from flask import send_file
        from app import private_path, sha256_file
        manual=Manual.query.filter_by(slug=slug,status="publicado",is_active=True,deleted_at=None).first_or_404()
        if not manual.file_path:
            abort(404)
        path=private_path(manual.file_path)
        if not path.is_file() or path.suffix.lower()!=".pdf":
            abort(404)
        with path.open("rb") as stream:
            if stream.read(5)!=b"%PDF-":
                abort(409)
        if manual.sha256 and sha256_file(path)!=manual.sha256:
            abort(409)
        response=send_file(path,mimetype="application/pdf",as_attachment=False,download_name=manual.slug+".pdf",conditional=True)
        response.headers["Content-Security-Policy"]="sandbox; default-src 'none'; frame-ancestors 'none'"
        response.headers["Cache-Control"]="private, no-store"
        return response

    @bp.get("/legal")
    def legal():
        return render_template("public/enterprise-legal.html", page_title="Centro legal | AFCyber Solutions")

    @bp.route("/admin/enterprise/productos", methods=["GET", "POST"])
    @bp.route("/admin/enterprise/productos/<int:product_id>", methods=["GET", "POST"])
    @login_required
    def manage_products(product_id=None):
        if not current_user.is_active_admin:
            abort(403)
        item = db.get_or_404(Program, product_id) if product_id else None
        profile = db.session.get(ProductProfile,item.id) if item else None
        errors = []
        if request.method == "POST":
            from app import slugify
            limits = {"name":180, "slug":180, "short_description":260, "description":20000,
                      "category":120, "operating_system":120, "version":60, "license_type":120,
                      "requirements":6000, "target_business":180}
            values = {key:request.form.get(key, "").strip() for key in limits}
            for key, limit in limits.items():
                if len(values[key]) > limit:
                    errors.append("El campo " + key + " supera el límite permitido.")
            if not all(values[k] for k in ["name", "short_description", "description"]):
                errors.append("Nombre y descripciones son obligatorios.")
            slug = slugify(values["slug"] or values["name"])
            if not slug or len(slug) > 180:
                errors.append("Indica un slug válido de hasta 180 caracteres.")
            state = request.form.get("status", "borrador")
            if state not in {"borrador", "publicado", "desactivado"}:
                errors.append("Estado de publicación inválido.")
            if state == "publicado" and request.form.get("verified") != "on":
                errors.append("Confirma que los datos comerciales han sido verificados antes de publicar.")
            advanced,advanced_errors=profile_input(request.form,profile)
            errors.extend(advanced_errors)
            duplicate = Program.query.filter_by(slug=slug).first()
            if duplicate and (not item or duplicate.id != item.id):
                errors.append("El slug ya está asignado a otro producto.")
            if not errors:
                if item is None:
                    item = Program(uuid=str(uuid.uuid4()), slug=slug)
                    db.session.add(item)
                for key, value in values.items():
                    setattr(item, key, value)
                item.slug = slug
                item.status = state
                item.is_active = state == "publicado"
                item.is_featured = request.form.get("is_featured") == "on"
                try:
                    db.session.flush()
                except IntegrityError:
                    db.session.rollback()
                    return render_template("admin/enterprise-products.html",item=item,profile=profile,errors=["Otro producto utiliza ese identificador."],items=Program.query.filter_by(deleted_at=None).order_by(Program.name).all()),409
                if profile is None:
                    profile=ProductProfile(product_id=item.id)
                    db.session.add(profile)
                for key,value in advanced.items():setattr(profile,key,value)
                try:
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
                    errors.append("No se pudo guardar: otro producto utiliza ese identificador.")
                else:
                    flash("Producto guardado. Los instaladores se administran por separado.", "success")
                    return redirect(url_for("enterprise.manage_products", product_id=item.id))
        return render_template("admin/enterprise-products.html", item=item, profile=profile, errors=errors,
                               items=Program.query.filter_by(deleted_at=None).order_by(Program.name).all()), (422 if errors else 200)

    app.register_blueprint(bp)
    from enterprise_media import register_media
    register_media(app)
    from enterprise_content import register_content
    register_content(app)
    from enterprise_android import register_android
    register_android(app)
    from enterprise_security import register_enterprise_security
    register_enterprise_security(app)
    from enterprise_catalog import register_catalog
    register_catalog(app)
    from enterprise_support import register_support
    register_support(app)
    from site_content import register_site_content
    register_site_content(app)
    from enterprise_downloads import register_downloads
    register_downloads(app)
