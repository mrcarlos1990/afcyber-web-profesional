"""Server-enforced administrative roles, transaction-bound audit and nonce CSP."""
import json
import os
import secrets
import uuid
from functools import wraps
from flask import Blueprint,Response,abort,g,has_request_context,redirect,render_template,request,url_for
from flask_login import current_user,login_required,logout_user
from sqlalchemy import event,select,func,inspect
from sqlalchemy.orm import Session
from sqlalchemy.exc import OperationalError
from extensions import db
from models import User,AdminAuditEvent,Program,Manual,Service,QuoteRequest,ContactMessage,EmailDelivery,utc_now

ROLE_DEFINITIONS={
 "owner":("Propietario",["*"]),
 "editor":("Editor de contenidos",["dashboard.read","catalog.write","content.write","documents.write","downloads.write","legal.write"]),
 "sales":("Comercial",["dashboard.read","leads.read","quotes.write","customers.read"]),
 "support":("Soporte",["dashboard.read","support.write","customers.read","documents.read"]),
}


class EnterpriseRole(db.Model):
    __tablename__="enterprise_role"
    slug=db.Column(db.String(40),primary_key=True)
    label=db.Column(db.String(80),nullable=False)
    permissions=db.Column(db.Text,nullable=False)


class EnterpriseUserRole(db.Model):
    __tablename__="enterprise_user_role"
    user_id=db.Column(db.Integer,db.ForeignKey("user.id"),primary_key=True)
    role_slug=db.Column(db.String(40),db.ForeignKey("enterprise_role.slug"),primary_key=True)
    active=db.Column(db.Boolean,nullable=False,default=True)
    __table_args__=(db.Index("ix_enterprise_user_role_role_active","role_slug","active"),)


def initialize_roles(initial_admin_id=None):
    for slug,(label,permissions) in ROLE_DEFINITIONS.items():
        if not db.session.get(EnterpriseRole,slug):
            db.session.add(EnterpriseRole(slug=slug,label=label,permissions=json.dumps(permissions)))
    db.session.flush()
    # Only the configured account newly created by the existing bootstrap can become the first owner.
    if initial_admin_id is not None and not db.session.query(EnterpriseUserRole).filter_by(role_slug="owner",active=True).first():
        key=(initial_admin_id,"owner")
        grant=db.session.get(EnterpriseUserRole,key)
        if grant is None:db.session.add(EnterpriseUserRole(user_id=initial_admin_id,role_slug="owner",active=True))
    db.session.commit()


def permissions():
    if not current_user.is_authenticated or not current_user.is_active_admin:
        return set()
    if hasattr(g,"enterprise_permissions"):
        return g.enterprise_permissions
    granted=set()
    rows=db.session.execute(select(EnterpriseRole.permissions).join(EnterpriseUserRole,EnterpriseUserRole.role_slug==EnterpriseRole.slug)
        .where(EnterpriseUserRole.user_id==current_user.id,EnterpriseUserRole.active.is_(True))).scalars()
    for payload in rows:
        try:
            value=json.loads(payload)
            if isinstance(value,list):granted.update(v for v in value if isinstance(v,str))
        except (ValueError,TypeError):pass
    g.enterprise_permissions=granted
    return granted


def can(permission):
    values=permissions()
    return "*" in values or permission in values


def required_permission(path):
    if path=="/admin":return "dashboard.read"
    mapping=[
        ("/admin/enterprise/roles","users.manage"),("/admin/enterprise/auditoria","audit.read"),
        ("/admin/users","users.manage"),("/admin/enterprise/catalogo","catalog.write"),("/admin/enterprise/recursos","catalog.write"),("/admin/enterprise/productos","catalog.write"),
        ("/admin/enterprise/imagenes","catalog.write"),("/admin/enterprise/conocimiento","catalog.write"),("/admin/applications","downloads.write"),
        ("/admin/downloads","downloads.write"),("/admin/enterprise/documentacion","documents.write"),
        ("/admin/enterprise/legal","legal.write"),("/admin/enterprise/textos","content.write"),("/admin/cotizaciones","quotes.write"),
        ("/admin/messages","leads.read"),("/admin/service-requests","support.write"),
        ("/admin/documents","signatures.write"),("/admin/document-templates","signatures.write"),
        ("/admin/settings","settings.write"),("/admin/hero","content.write"),("/admin/about","content.write"),
        ("/admin/ceo","content.write"),("/admin/services","content.write"),("/admin/plans","content.write"),
        ("/admin/portfolio","content.write"),("/admin/testimonials","content.write"),("/admin/faq","content.write"),
        ("/admin/social","content.write"),
    ]
    for prefix,permission in mapping:
        if path==prefix or path.startswith(prefix+"/"):return permission
    return "owner.only"


def can_admin_url(url):
    return not url.startswith("/admin") or can(required_permission(url.split("?",1)[0]))


def owner_count():
    return db.session.query(func.count()).select_from(EnterpriseUserRole).join(User,User.id==EnterpriseUserRole.user_id).filter(
        EnterpriseUserRole.role_slug=="owner",EnterpriseUserRole.active.is_(True),User.is_active_admin.is_(True)).scalar()


@event.listens_for(Session,"before_flush")
def audit_admin_changes(session,flush_context,instances):
    if not has_request_context() or not request.path.startswith("/admin") or request.method!="POST" or not current_user.is_authenticated:
        return
    seen=getattr(g,"enterprise_audit_seen",set());g.enterprise_audit_seen=seen
    for action,objects in [("create",list(session.new)),("update",list(session.dirty)),("delete",list(session.deleted))]:
        for obj in objects:
            if isinstance(obj,AdminAuditEvent) or not hasattr(obj,"__tablename__"):
                continue
            if action=="update" and not session.is_modified(obj,include_collections=False):continue
            marker=(action,id(obj))
            if marker in seen:continue
            seen.add(marker)
            session.info.setdefault("enterprise_audit_pending",[]).append((obj,action,current_user.id,request.endpoint))


@event.listens_for(Session,"after_flush_postexec")
def append_audit(session,flush_context):
    for obj,action,actor,endpoint in session.info.pop("enterprise_audit_pending",[]):
        identifier=getattr(obj,"id",None)
        primary={c.key:getattr(obj,c.key,None) for c in inspect(obj).mapper.primary_key}
        session.add(AdminAuditEvent(uuid=str(uuid.uuid4()),actor_id=actor,action="enterprise_"+action,
            item_type=obj.__tablename__[:80],item_id=identifier if isinstance(identifier,int) else None,
            detail=json.dumps({"endpoint":endpoint,"primary_key":primary})))


@event.listens_for(Session,"after_rollback")
def clear_failed_audit(session):
    session.info.pop("enterprise_audit_pending",None)


def dashboard_response():
    totals={"programs":Program.query.filter_by(deleted_at=None).count(),"manuals":Manual.query.filter_by(deleted_at=None).count(),"services":Service.query.count()}
    if can("quotes.write"):
        totals["quotes"]=QuoteRequest.query.count()
        totals["pending_quotes"]=QuoteRequest.query.filter(QuoteRequest.status.in_(["RECIBIDA","EN_REVISION"])).count()
    messages=ContactMessage.query.order_by(ContactMessage.created_at.desc()).limit(6).all() if can("leads.read") else []
    return render_template("admin/enterprise-dashboard.html",totals=totals,messages=messages)


def register_enterprise_security(app):
    bp=Blueprint("enterprise_security",__name__)

    @app.before_request
    def enforce_access():
        g.csp_nonce=secrets.token_urlsafe(24)
        if request.path=="/admin/login" and request.method=="POST":
            from quotations import rate_limit
            if not rate_limit("admin-login-ip",10,300):
                return Response("Demasiados intentos. Espera unos minutos.",status=429,headers={"Retry-After":"300"})
        if not request.path.startswith("/admin") or request.path in {"/admin/login","/admin/logout"}:
            return
        if not current_user.is_authenticated:return
        if not current_user.is_active_admin:
            logout_user();abort(403)
        if not can(required_permission(request.path)):abort(403)
        if request.method=="POST" and request.path.startswith("/admin/users/") and request.form.get("is_active_admin")!="on":
            value=request.path.rsplit("/",1)[-1]
            if value.isdecimal() and len(value)<11:
                db.session.execute(select(EnterpriseRole).where(EnterpriseRole.slug=="owner").with_for_update())
                grant=db.session.get(EnterpriseUserRole,(int(value),"owner"))
                if grant and grant.active and owner_count()<=1:abort(409,description="Debe conservarse un propietario activo.")

    @app.context_processor
    def security_context():
        return {"csp_nonce":getattr(g,"csp_nonce",""),"can":can,"can_admin_url":can_admin_url,"public_base_url":os.getenv("BASE_URL",request.url_root).rstrip("/")}

    @app.after_request
    def security_headers(response):
        nonce=getattr(g,"csp_nonce",secrets.token_urlsafe(24))
        policy=("default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; form-action 'self'; "
            "script-src 'self' 'nonce-"+nonce+"' https://cdn.jsdelivr.net https://www.googletagmanager.com; "
            "script-src-attr 'none'; style-src 'self' 'nonce-"+nonce+"' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com; "
            "style-src-attr 'unsafe-inline'; img-src 'self' data: blob: https:; font-src 'self' https://cdnjs.cloudflare.com data:; "
            "connect-src 'self' https://www.google-analytics.com https://region1.google-analytics.com https://www.googletagmanager.com; frame-src 'none'")
        response.headers.setdefault("Content-Security-Policy",policy)
        if request.path.startswith("/admin"):
            response.headers["Cache-Control"]="private, no-store"
            response.headers["X-Robots-Tag"]="noindex, nofollow"
        if request.is_secure:
            response.headers.setdefault("Strict-Transport-Security","max-age=31536000")
        return response

    @app.errorhandler(OperationalError)
    def database_unavailable(error):
        try:
            db.session.rollback()
        except Exception:
            app.logger.warning("database_rollback_failed")
        app.logger.error("database_unavailable")
        return Response('<!doctype html><html lang="es"><meta charset="utf-8"><title>AFCyber Solutions</title><h1>Servicio temporalmente no disponible</h1><p>Inténtalo de nuevo en unos minutos.</p></html>',status=503,
            mimetype="text/html",headers={"Retry-After":"30","Cache-Control":"no-store"})

    @bp.route("/admin/enterprise/roles",methods=["GET","POST"])
    @login_required
    def roles():
        if not can("users.manage"):abort(403)
        if request.method=="POST":
            if request.form.get("confirm")!="on":abort(422)
            user_id=request.form.get("user_id",type=int)
            if user_id is None or not 1<=user_id<=2147483647:abort(422)
            target=db.get_or_404(User,user_id)
            selected=set(request.form.getlist("roles"))
            known={r.slug for r in EnterpriseRole.query.all()}
            if not selected.issubset(known):abort(422)
            db.session.execute(select(EnterpriseRole).where(EnterpriseRole.slug=="owner").with_for_update())
            owner=db.session.get(EnterpriseUserRole,(target.id,"owner"))
            if owner and owner.active and "owner" not in selected and owner_count()<=1:abort(409)
            existing={g.role_slug:g for g in EnterpriseUserRole.query.filter_by(user_id=target.id).all()}
            for slug,grant in existing.items():grant.active=slug in selected
            for slug in selected-existing.keys():db.session.add(EnterpriseUserRole(user_id=target.id,role_slug=slug,active=True))
            db.session.commit()
            return redirect(url_for("enterprise_security.roles"))
        roles=EnterpriseRole.query.order_by(EnterpriseRole.slug).all()
        grants={}
        for grant in EnterpriseUserRole.query.filter_by(active=True):grants.setdefault(grant.user_id,set()).add(grant.role_slug)
        return render_template("admin/enterprise-roles.html",users=User.query.order_by(User.name).all(),roles=roles,grants=grants)

    @bp.get("/admin/enterprise/auditoria")
    @login_required
    def audit():
        if not can("audit.read"):abort(403)
        query=AdminAuditEvent.query
        kind=request.args.get("tipo","")[:80]
        if kind:query=query.filter_by(item_type=kind)
        page=min(10000,max(1,request.args.get("pagina",1,type=int)))
        pagination=query.order_by(AdminAuditEvent.created_at.desc(),AdminAuditEvent.id.desc()).paginate(page=page,per_page=30,error_out=False)
        return render_template("admin/enterprise-audit.html",pagination=pagination,kind=kind)

    app.register_blueprint(bp)
