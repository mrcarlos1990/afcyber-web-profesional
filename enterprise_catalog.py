"""Managed commercial profiles and resources layered on the existing Program catalog."""
import json
from decimal import Decimal,InvalidOperation
from pathlib import Path
from urllib.parse import urlsplit
import re
import uuid
from werkzeug.utils import secure_filename
from flask import Blueprint,abort,current_app,flash,redirect,render_template,request,send_file,url_for
from flask_login import current_user,login_required
from sqlalchemy.exc import IntegrityError
from extensions import db
from models import Program,Manual,DownloadEvent,utc_now
from enterprise_content import ProductManual
from enterprise_media import ProductImage,image_source

STATUSES={"DISPONIBLE","EN_DESARROLLO","PROXIMAMENTE","NO_CONFIRMADO"}


class ProductProfile(db.Model):
    __tablename__="enterprise_product_profile"
    product_id=db.Column(db.Integer,db.ForeignKey("program.id"),primary_key=True)
    legacy_id=db.Column(db.String(180),unique=True)
    commercial_status=db.Column(db.String(20),nullable=False,default="NO_CONFIRMADO")
    features=db.Column(db.Text,nullable=False,default="")
    benefits=db.Column(db.Text,nullable=False,default="")
    keywords=db.Column(db.Text,nullable=False,default="")
    faqs=db.Column(db.Text,nullable=False,default="[]")
    video_url=db.Column(db.String(500))
    seo_title=db.Column(db.String(180))
    seo_description=db.Column(db.String(320))
    price=db.Column(db.Numeric(12,2))
    currency=db.Column(db.String(3))
    demo_available=db.Column(db.Boolean,nullable=False,default=True)
    is_internal=db.Column(db.Boolean,nullable=False,default=False)
    __table_args__=(db.CheckConstraint("commercial_status IN ('DISPONIBLE','EN_DESARROLLO','PROXIMAMENTE','NO_CONFIRMADO')",name="ck_enterprise_product_status"),
        db.CheckConstraint("price IS NULL OR (price>=0 AND price<=9999999999.99 AND currency IS NOT NULL AND currency IN ('DOP','USD','EUR'))",name="ck_enterprise_product_price"),)


class ProductRelease(db.Model):
    __tablename__="enterprise_product_release"
    id=db.Column(db.Integer,primary_key=True)
    product_id=db.Column(db.Integer,db.ForeignKey("program.id"),nullable=False,index=True)
    version=db.Column(db.String(60),nullable=False)
    platform=db.Column(db.String(120),nullable=False)
    release_notes=db.Column(db.Text,nullable=False,default="")
    published_on=db.Column(db.Date)
    published=db.Column(db.Boolean,nullable=False,default=False)
    file_path=db.Column(db.String(255))
    sha256=db.Column(db.String(64))
    file_size=db.Column(db.Integer,nullable=False,default=0)
    created_at=db.Column(db.DateTime,nullable=False,default=utc_now)
    # Distribución por plataforma. platform_code vacío identifica recursos anteriores.
    platform_code=db.Column(db.String(20))
    architecture=db.Column(db.String(20))
    status=db.Column(db.String(20),nullable=False,default="borrador",server_default="borrador")
    is_current=db.Column(db.Boolean,nullable=False,default=False,server_default=db.false())
    provider=db.Column(db.String(20),nullable=False,default="local",server_default="local")
    original_name=db.Column(db.String(200))
    mime_type=db.Column(db.String(100))
    package_id=db.Column(db.String(255))
    version_code=db.Column(db.BigInteger)
    min_os=db.Column(db.String(80))
    signature_status=db.Column(db.String(20))
    signature_detail=db.Column(db.String(300))
    signer_sha256=db.Column(db.String(64))
    signer_name=db.Column(db.String(300))
    warnings=db.Column(db.Text,nullable=False,default="[]",server_default="[]")
    uploaded_by=db.Column(db.Integer,db.ForeignKey("user.id"))
    published_by=db.Column(db.Integer,db.ForeignKey("user.id"))
    published_at=db.Column(db.DateTime)
    retired_at=db.Column(db.DateTime)
    __table_args__=(db.UniqueConstraint("product_id","version","platform",name="uq_enterprise_release_identity"),
        db.CheckConstraint("status IN ('borrador','publicado','anterior','retirado')",name="ck_enterprise_release_status"),
        db.Index("uq_enterprise_release_current","product_id","platform_code","architecture",unique=True,
            postgresql_where=db.text("is_current"),sqlite_where=db.text("is_current=1")))


class ProductOffer(db.Model):
    __tablename__="enterprise_product_offer"
    id=db.Column(db.Integer,primary_key=True)
    product_id=db.Column(db.Integer,db.ForeignKey("program.id"),nullable=False,index=True)
    name=db.Column(db.String(120),nullable=False)
    description=db.Column(db.String(2000),nullable=False)
    price=db.Column(db.Numeric(12,2))
    currency=db.Column(db.String(3))
    published=db.Column(db.Boolean,nullable=False,default=False)
    __table_args__=(db.UniqueConstraint("product_id","name",name="uq_enterprise_offer_name"),
        db.CheckConstraint("price IS NULL OR (price>=0 AND price<=9999999999.99 AND currency IS NOT NULL AND currency IN ('DOP','USD','EUR'))",name="ck_enterprise_offer_price"),)


def lines(value):
    return [s.strip() for s in (value or "").splitlines() if s.strip()]


def amount(raw,currency):
    if not raw.strip():return None,None
    try:
        value=Decimal(raw)
        if not value.is_finite() or value<0 or value>Decimal("9999999999.99") or value.as_tuple().exponent < -2 or currency not in {"DOP","USD","EUR"}:
            raise ValueError()
        return value,currency
    except (InvalidOperation,ValueError):
        raise ValueError("Indica un precio no negativo, con hasta dos decimales y moneda DOP, USD o EUR.")


def profile_input(form,existing=None):
    errors=[];values={}
    limits={"features":12000,"benefits":8000,"keywords":4000,"seo_title":180,"seo_description":320,"video_url":500}
    for key,limit in limits.items():
        values[key]=form.get(key,getattr(existing,key,"") or "").strip()
        if len(values[key])>limit:errors.append("El campo "+key+" supera el límite permitido.")
    status=form.get("commercial_status",existing.commercial_status if existing else "NO_CONFIRMADO")
    if status not in STATUSES:errors.append("Estado comercial no válido.")
    values["commercial_status"]=status
    if values["video_url"]:
        try:
            parsed=urlsplit(values["video_url"])
            valid=parsed.scheme=="https" and parsed.hostname in {"youtube.com","www.youtube.com","youtu.be","vimeo.com","www.vimeo.com"} and not parsed.username and not parsed.password and parsed.port in {None,443}
        except ValueError:valid=False
        if not valid:errors.append("El video debe ser un enlace HTTPS válido de YouTube o Vimeo, sin credenciales.")
    try:values["price"],values["currency"]=amount(form.get("price",str(existing.price) if existing and existing.price is not None else ""),form.get("currency",existing.currency if existing else "") or "")
    except ValueError as exc:errors.append(str(exc))
    pairs=[]
    if "profile_present" in form:
        questions=form.getlist("faq_question");answers=form.getlist("faq_answer")
        if len(questions)!=len(answers) or len(questions)>20:errors.append("Indica un máximo de 20 preguntas con sus respuestas.")
        for q,a in zip(questions,answers):
            if not q.strip() and not a.strip():continue
            if not q.strip() or not a.strip() or len(q)>300 or len(a)>3000:errors.append("Cada pregunta necesita respuesta (máximo 300 y 3000 caracteres).")
            else:pairs.append({"question":q.strip(),"answer":a.strip()})
        values["demo_available"]=form.get("demo_available")=="on"
        values["is_internal"]=form.get("is_internal")=="on"
    else:
        pairs=json.loads(existing.faqs) if existing else []
        values["demo_available"]=existing.demo_available if existing else True
        values["is_internal"]=existing.is_internal if existing else False
    values["faqs"]=json.dumps(pairs,ensure_ascii=False)
    return values,errors


def catalog_products():
    from assistant import normalize
    raw=json.loads((Path(__file__).resolve().parent/"static/data/products.json").read_text(encoding="utf-8"))["products"]
    programs=Program.query.filter_by(deleted_at=None).order_by(Program.id).all()
    profiles={p.product_id:p for p in ProductProfile.query.all()}
    managed_names={normalize(p.name) for p in programs}
    managed_ids={p.legacy_id for p in profiles.values() if p.legacy_id}
    result=[dict(p) for p in raw if normalize(p["name"]) not in managed_names and p["id"] not in managed_ids]
    covers={}
    for image in ProductImage.query.filter_by(visible=True).order_by(ProductImage.is_cover.desc(),ProductImage.position,ProductImage.id):
        covers.setdefault(image.product_id,image_source(image))
    manual_map={}
    for link,manual in db.session.query(ProductManual,Manual).join(Manual,Manual.id==ProductManual.manual_id).filter(Manual.status=="publicado",Manual.is_active.is_(True),Manual.deleted_at.is_(None)):
        manual_map.setdefault(link.product_id,[]).append({"title":manual.title,"version":manual.version,"url":url_for("manual_detail",slug=manual.slug)})
    direct={p.manual_id for p in programs if p.manual_id}
    direct_manuals={m.id:m for m in Manual.query.filter(Manual.id.in_(sorted(direct)),Manual.status=="publicado",Manual.is_active.is_(True),Manual.deleted_at.is_(None))} if direct else {}
    for item in programs:
        manual=direct_manuals.get(item.manual_id)
        entry=manual and {"title":manual.title,"version":manual.version,"url":url_for("manual_detail",slug=manual.slug)}
        if entry and entry not in manual_map.get(item.id,[]):manual_map.setdefault(item.id,[]).append(entry)
    for item in programs:
        profile=profiles.get(item.id)
        if not item.is_active or item.status!="publicado" or (profile and profile.is_internal):continue
        # Licensing tools stay private unless separately authorized in deployment configuration.
        internal_name="license manager" in normalize(item.name)
        if internal_name and current_app.config.get("ALLOW_LICENSE_MANAGER_PUBLICATION") is not True:continue
        result.append(dict(id=profile.legacy_id if profile and profile.legacy_id else "programa-"+item.slug,program_id=item.id,
            name=item.name,description=item.short_description,category=item.category,main_function=item.short_description,
            features=lines(profile.features) if profile else [],modules=[],benefits=lines(profile.benefits) if profile else [],
            recommended_business=item.target_business or "",platform=item.operating_system or "",requirements=item.requirements or "",
            commercial_status=profile.commercial_status if profile else "NO_CONFIRMADO",license=item.license_type if item.license_type not in {"A definir","Por definir"} else "",
            support_email="soporte@afcybersolutions.com.do",url=url_for("program_detail",slug=item.slug),image=covers.get(item.id,""),
            quote_available=True,icon="fa-box",keywords=[item.name,item.category]+(lines(profile.keywords)+lines(profile.features) if profile else []),
            manuals=manual_map.get(item.id,[]),faqs=json.loads(profile.faqs) if profile else [],
            price=str(profile.price) if profile and profile.price is not None else None,currency=profile.currency if profile else None,
            sources=["Catálogo empresarial administrado"] ))
    for product in result:
        if product.get("commercial_status") not in STATUSES:product["commercial_status"]="NO_CONFIRMADO"
        image=product.get("image","")
        if image and not image.startswith(("/suite/imagen/","/static/images/productos/")) and not (image.startswith("/static/") and ".." not in image and (Path(__file__).resolve().parent/image.lstrip("/")).is_file()):product["image"]=""
    return result


def is_public_program(item,profile=None):
    from assistant import normalize
    profile=profile if profile is not None else db.session.get(ProductProfile,item.id)
    return bool(item.is_active and item.status=="publicado" and item.deleted_at is None and not (profile and profile.is_internal)
        and ("license manager" not in normalize(item.name) or current_app.config.get("ALLOW_LICENSE_MANAGER_PUBLICATION") is True))


def public_product(slug):
    from assistant import normalize
    item=Program.query.filter_by(slug=slug,status="publicado",is_active=True,deleted_at=None).first_or_404()
    profile=db.session.get(ProductProfile,item.id)
    if (profile and profile.is_internal) or ("license manager" in normalize(item.name) and current_app.config.get("ALLOW_LICENSE_MANAGER_PUBLICATION") is not True):abort(404)
    return item,profile


def product_response(slug):
    import os
    item,profile=public_product(slug)
    releases=ProductRelease.query.filter(ProductRelease.product_id==item.id,ProductRelease.status!="retirado",db.or_(ProductRelease.published.is_(True),ProductRelease.status=="anterior")).order_by(ProductRelease.published_on.desc().nullslast(),ProductRelease.id.desc()).all()
    offers=ProductOffer.query.filter_by(product_id=item.id,published=True).order_by(ProductOffer.id).all()
    manual_ids=[r.manual_id for r in ProductManual.query.filter_by(product_id=item.id)]
    if item.manual_id:manual_ids.append(item.manual_id)
    manuals=Manual.query.filter(Manual.id.in_(manual_ids),Manual.status=="publicado",Manual.is_active.is_(True),Manual.deleted_at.is_(None)).all() if manual_ids else []
    canonical=os.getenv("BASE_URL",request.url_root).rstrip("/")+url_for("program_detail",slug=item.slug)
    from enterprise_downloads import product_editions
    editions=product_editions(item)
    schema={"@context":"https://schema.org","@type":"SoftwareApplication","name":item.name,"description":item.short_description,"url":canonical}
    if item.operating_system:schema["operatingSystem"]=item.operating_system
    if editions:schema.update(softwareVersion=editions[0]["version"],operatingSystem=", ".join(e["platform_label"] for e in editions))
    if profile and profile.price is not None:schema["offers"]={"@type":"Offer","price":str(profile.price),"priceCurrency":profile.currency}
    return render_template("public/enterprise-product.html",item=item,profile=profile,releases=releases,editions=editions,offers=offers,manuals=manuals,
        features=lines(profile.features) if profile else [],benefits=lines(profile.benefits) if profile else [],faqs=json.loads(profile.faqs) if profile else [],
        schema=schema,page_title=profile.seo_title if profile and profile.seo_title else item.name+" | AFCyber Solutions",
        page_description=profile.seo_description if profile and profile.seo_description else item.short_description,page_canonical=canonical)


def register_catalog(app):
    bp=Blueprint("enterprise_catalog",__name__)

    @bp.get("/suite/<slug>")
    def product(slug):return product_response(slug)

    @bp.post("/admin/enterprise/catalogo/importar")
    @login_required
    def import_legacy():
        from enterprise_security import can
        from assistant import normalize
        if not can("catalog.write"):abort(403)
        if request.form.get("confirm")!="on":abort(422)
        raw=json.loads((Path(__file__).resolve().parent/"static/data/products.json").read_text(encoding="utf-8"))["products"]
        known={normalize(p.name):p for p in Program.query.filter_by(deleted_at=None)}
        for source in raw:
            item=known.get(normalize(source["name"]))
            if item is None:
                item=Program(uuid=str(uuid.uuid4()),slug=source["id"],name=source["name"],version="",short_description=source["description"],description=source["description"],category=source["category"],
                    operating_system=source.get("platform", ""),architecture="",target_business=source.get("recommended_business",""),requirements=source.get("requirements",""),license_type=source.get("license",""),status="publicado",is_active=True)
                db.session.add(item);db.session.flush()
            if db.session.get(ProductProfile,item.id) is None:
                db.session.add(ProductProfile(product_id=item.id,legacy_id=source["id"],commercial_status=source.get("commercial_status","NO_CONFIRMADO"),features="\n".join(source.get("features",[])),
                    benefits="\n".join(source.get("benefits",[])),keywords="\n".join(source.get("keywords",[]))))
        try:db.session.commit()
        except IntegrityError:db.session.rollback();abort(409)
        flash("Catálogo existente importado sin sobrescribir fichas administradas. No se añadieron productos nuevos no verificados.","success")
        return redirect(url_for("enterprise.manage_products"))

    def resource_page(item,errors=None):
        return render_template("admin/enterprise-resources.html",item=item,errors=errors or [],releases=ProductRelease.query.filter_by(product_id=item.id,platform_code=None).order_by(ProductRelease.id.desc()).all(),offers=ProductOffer.query.filter_by(product_id=item.id).order_by(ProductOffer.id).all())

    @bp.route("/admin/enterprise/productos/<int:product_id>/recursos",methods=["GET","POST"])
    @login_required
    def resources(product_id):
        from enterprise_security import can
        if not can("catalog.write"):abort(403)
        item=db.get_or_404(Program,product_id)
        if request.method=="GET":return resource_page(item)
        errors=[];kind=request.form.get("kind")
        published=request.form.get("published")=="on"
        if published and request.form.get("verified")!="on":errors.append("Confirma que los datos publicados fueron verificados.")
        if kind=="release":
            version=request.form.get("version","").strip();platform=request.form.get("platform","").strip();notes=request.form.get("release_notes","").strip()
            if not version or len(version)>60 or not platform or len(platform)>120 or len(notes)>12000:errors.append("Indica versión y plataforma verificadas, y notas de hasta 12000 caracteres.")
            if ProductRelease.query.filter_by(product_id=item.id,version=version,platform=platform).first():errors.append("Esta versión/plataforma ya existe.")
            from app import parse_date
            date_value=request.form.get("published_on","").strip();date=parse_date(date_value)
            if date_value and not date:errors.append("Fecha de publicación inválida.")
            if not errors:
                upload=None;file=request.files.get("installer")
                if file and file.filename:
                    from app import save_private_upload,ALLOWED_PROGRAM_FILES,INSTALLER_STORAGE
                    upload=save_private_upload(file,ALLOWED_PROGRAM_FILES,INSTALLER_STORAGE)
                    if not upload:errors.append("El instalador no superó la validación.")
                if not errors:db.session.add(ProductRelease(product_id=item.id,version=version,platform=platform,release_notes=notes,published_on=date,published=published,
                    file_path=upload["relative_path"] if upload else None,sha256=upload["sha256"] if upload else None,file_size=upload["size"] if upload else 0))
        elif kind=="offer":
            name=request.form.get("name","").strip();description=request.form.get("description","").strip()
            if not name or len(name)>120 or not description or len(description)>2000:errors.append("Indica nombre y descripción del plan.")
            if ProductOffer.query.filter_by(product_id=item.id,name=name).first():errors.append("Este plan ya existe.")
            try:price,currency=amount(request.form.get("price",""),request.form.get("currency",""))
            except ValueError as exc:errors.append(str(exc));price=currency=None
            if not errors:db.session.add(ProductOffer(product_id=item.id,name=name,description=description,price=price,currency=currency,published=published))
        else:errors.append("Tipo de recurso inválido.")
        if errors:return resource_page(item,errors),422
        try:db.session.commit()
        except IntegrityError:db.session.rollback();return resource_page(item,["Otra operación registró este recurso. Revisa los datos."]),409
        return redirect(url_for("enterprise_catalog.resources",product_id=item.id))

    @bp.post("/admin/enterprise/recursos/<kind>/<int:identifier>/ocultar")
    @login_required
    def hide_resource(kind,identifier):
        from enterprise_security import can
        if not can("catalog.write"):abort(403)
        if request.form.get("confirm")!="on":abort(422)
        model={"release":ProductRelease,"offer":ProductOffer}.get(kind)
        if model is None:abort(404)
        item=db.get_or_404(model,identifier)
        if kind=="release" and item.platform_code:abort(404)
        item.published=False;db.session.commit()
        return redirect(url_for("enterprise_catalog.resources",product_id=item.product_id))

    @bp.get("/suite/version/<int:identifier>/descargar")
    def download_release(identifier):
        from app import private_path,sha256_file,request_ip_hash,request_user_agent_hash
        release=db.get_or_404(ProductRelease,identifier)
        parent=db.get_or_404(Program,release.product_id);public_product(parent.slug)
        if not release.published or not release.file_path or not release.sha256:abort(404)
        if release.platform_code:
            from enterprise_downloads import serve_release
            return serve_release(release,parent)
        target=private_path(release.file_path)
        if not target.is_file():abort(404)
        if sha256_file(target)!=release.sha256:abort(409)
        db.session.add(DownloadEvent(uuid=str(uuid.uuid4()),item_type="enterprise_release",item_id=release.id,item_slug=parent.slug,ip_hash=request_ip_hash(),user_agent_hash=request_user_agent_hash()));db.session.commit()
        response=send_file(target,as_attachment=True,download_name=secure_filename(parent.slug+"-"+release.version)+target.suffix,conditional=True)
        response.headers["Cache-Control"]="private, no-store";return response

    app.jinja_env.filters["from_json"] = json.loads
    app.register_blueprint(bp)
