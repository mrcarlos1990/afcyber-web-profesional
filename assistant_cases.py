"""Solicitudes desde el chat y seguimiento comercial y de soporte sobre los registros que ya existen."""
import hashlib
import re
import secrets
from datetime import date, datetime, timedelta

import click
from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from extensions import db
from knowledge_base import PLATFORMS, AssistantQuestion
from models import Customer, Program, QuoteRequest, ServiceRequest, User, utc_now
from quotations import STATES, create_quote, deliver_quote, rate_limit, submission_key

KINDS = {"cotizacion": "Cotización", "licencia": "Licencia", "asesor": "Asesor", "soporte": "Soporte"}
SUPPORT_STATES = {"recibida": "Recibida", "en_revision": "En revisión", "esperando_cliente": "Esperando al cliente", "resuelta": "Resuelta", "cerrada": "Cerrada"}
CHANNELS = {"asistente": "Asistente", "web": "Formulario web"}
LATE_HOURS = 24
MAIL_LIMIT = 5


class Case(db.Model):
    """Seguimiento de una cotización o de una solicitud de soporte; la solicitud conserva su propio registro."""
    __tablename__ = "enterprise_case"
    id = db.Column(db.Integer, primary_key=True)
    quote_id = db.Column(db.Integer, db.ForeignKey("quote_request.id"), unique=True)
    service_request_id = db.Column(db.Integer, db.ForeignKey("service_request.id"), unique=True)
    kind = db.Column(db.String(20), nullable=False)
    channel = db.Column(db.String(20), nullable=False, default="web")
    product_id = db.Column(db.Integer, db.ForeignKey("program.id"), index=True)
    platform = db.Column(db.String(20), nullable=False, default="")
    assignee_id = db.Column(db.Integer, db.ForeignKey("user.id"), index=True)
    next_follow_up = db.Column(db.Date, index=True)
    closed_at = db.Column(db.DateTime)
    submission_key = db.Column(db.String(64), unique=True)
    # Solo soporte: las cotizaciones llevan su correo en QuoteMail.
    mail_status = db.Column(db.String(20), nullable=False, default="")
    mail_attempts = db.Column(db.Integer, nullable=False, default=0)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    __table_args__ = (db.CheckConstraint("(quote_id IS NULL) <> (service_request_id IS NULL)", name="ck_enterprise_case_one_request"),)


class CaseNote(db.Model):
    __tablename__ = "enterprise_case_note"
    id = db.Column(db.Integer, primary_key=True)
    case_id = db.Column(db.Integer, db.ForeignKey("enterprise_case.id"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    text = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utc_now)


def support_number(item):
    return f"SOP-{item.created_at.year}-{item.id:06d}"


# --- Chat --------------------------------------------------------------------

def new_nonce():
    """Identifica un formulario: repetir el envío devuelve la misma solicitud, nunca otra."""
    nonce = secrets.token_urlsafe(24)
    session["assistant_nonces"] = (session.get("assistant_nonces") or [])[-3:] + [nonce]
    return nonce


def read_form(products):
    """Valida con los mismos límites que los formularios de la web."""
    from app import normalize_email
    values = {key: request.form.get(key, "").strip() for key in ("kind", "product", "platform", "need", "summary", "name", "company", "phone", "email", "budget")}
    limits = {"name": 160, "company": 160, "phone": 60, "email": 160, "budget": 120, "need": 3000, "summary": 400, "kind": 20, "product": 180, "platform": 20}
    errors = {}
    for key, limit in limits.items():
        if len(values[key]) > limit:
            errors[key] = f"Usa menos de {limit} caracteres."
    if values["kind"] not in KINDS:
        errors["kind"] = "Elige qué necesitas."
    product = next((item for item in products if item["id"] == values["product"]), None)
    if values["product"] and product is None:
        errors["product"] = "Elige un programa de la lista."
    if values["platform"] not in PLATFORMS:
        errors["platform"] = "Elige un equipo de la lista."
    if not values["name"]:
        errors["name"] = "Escribe tu nombre."
    if not values["need"]:
        errors["need"] = "Cuéntanos qué necesitas."
    email = normalize_email(values["email"])
    if values["email"] and not email:
        errors["email"] = "Revisa el correo."
    if values["phone"] and not re.fullmatch(r"[+()\d\s.-]{6,60}", values["phone"]):
        errors["phone"] = "Revisa el teléfono."
    if values["kind"] == "asesor":
        if not values["email"] and not values["phone"]:
            errors["phone"] = "Escribe un teléfono o un correo."
    else:
        if not values["email"]:
            errors["email"] = "Escribe tu correo."
        if not values["phone"]:
            errors["phone"] = "Escribe tu teléfono."
    if re.search(r"\b[A-Z0-9]{4,8}(?:-[A-Z0-9]{4,8}){2,}\b", (values["need"] + " " + values["summary"]).upper()) and re.search(r"\d", values["need"] + values["summary"]):
        errors["need"] = "Quita la clave de licencia: no la necesitamos completa."
    values["email"] = email or ""
    return values, product, errors


def subject_of(values, product):
    prefix = {"licencia": "Licencia: ", "soporte": "Soporte: ", "asesor": "Asesoría: "}.get(values["kind"], "")
    return (prefix + (product["name"] if product else "Consulta general"))[:160]


def description_of(values):
    lines = [values["need"], "", "Enviado desde el asistente virtual."]
    if values["platform"]:
        lines.append("Equipo: " + PLATFORMS[values["platform"]])
    if values["summary"]:
        lines.append("Resumen de la conversación: " + values["summary"])
    return "\n".join(lines)


def outcome(case):
    """Lo que de verdad ocurrió, sin dar por entregado un correo pendiente."""
    if case.quote_id:
        quote = db.session.get(QuoteRequest, case.quote_id)
        number, sent = quote.number, any(job.kind == "cliente" and job.status == "ENVIADO" for job in quote.mail_jobs)
    else:
        number, sent = support_number(db.session.get(ServiceRequest, case.service_request_id)), False
    return dict(saved=True, reference=number, status="Solicitud registrada", mail="Correo enviado: te mandamos una copia." if sent else "",
                text="El equipo la revisará y te responderá por los datos que dejaste. Todavía no hay un asesor conectado a este chat.")


def notify_support(case):
    """Avisa al buzón de soporte. Si falla, la solicitud sigue guardada y el aviso queda pendiente."""
    from app import local_email_timestamp, notification_recipient, send_configured_email
    if case.mail_status == "ENVIADO" or case.mail_attempts >= MAIL_LIMIT:
        return False
    item = db.session.get(ServiceRequest, case.service_request_id)
    case.mail_attempts += 1
    try:
        delivery = send_configured_email(notification_recipient(item.requested_service, "support"), f"Nueva solicitud de soporte {support_number(item)}",
            f"Solicitud: {support_number(item)}\nFecha: {local_email_timestamp(item.created_at):%d/%m/%Y %H:%M} (República Dominicana)\nNombre: {item.customer.full_name}\nCorreo: {item.customer.email}\n"
            f"Teléfono: {item.customer.phone}\nPrograma: {item.requested_service}\n\n{item.need_description}",
            "service_request_notification", reply_to=item.customer.email, message_id=f"<afcyber-support-{item.id}@afcybersolutions.com.do>", max_retries_override=0)
        case.mail_status = "ENVIADO" if delivery.status in {"enviado", "aceptado"} else "PENDIENTE" if delivery.status == "omitido" else "FALLIDO"
        if delivery.status == "omitido":
            case.mail_attempts -= 1
        db.session.commit()
    except Exception:
        db.session.rollback()
        case.mail_status, case.mail_attempts = "FALLIDO", case.mail_attempts + 1
        db.session.commit()
        current_app.logger.warning("support_mail_failed request_id=%s", item.id)
    return case.mail_status == "ENVIADO"


def save_support(values, product, key):
    from app import CONSENT_VERSION, make_uuid, request_ip_hash
    customer = Customer(uuid=make_uuid(), full_name=values["name"], company=values["company"], email=values["email"], phone=values["phone"])
    db.session.add(customer)
    db.session.flush()
    item = ServiceRequest(uuid=make_uuid(), customer_id=customer.id, requested_service=subject_of(values, product), service_type="Soporte de software", need_description=description_of(values),
                          accepted_privacy=True, accepted_contact=True, accepted_e_signature=False, confirmed_accuracy=True, consent_version=CONSENT_VERSION, consent_ip_hash=request_ip_hash(), status="recibida")
    db.session.add(item)
    db.session.flush()
    case = Case(service_request_id=item.id, kind="soporte", channel="asistente", product_id=product and product.get("program_id"), platform=values["platform"], submission_key=key, mail_status="PENDIENTE")
    db.session.add(case)
    db.session.commit()
    return case


def save_quote(values, product, nonce):
    from app import send_configured_email
    quote, created = create_quote(dict(name=values["name"], company=values["company"], phone=values["phone"], email=values["email"], requested_service=subject_of(values, product),
                                       description=description_of(values), budget=values["budget"]), nonce, include_customer=bool(values["email"]), request_type="contacto" if values["kind"] == "asesor" else "cotizacion")
    case = Case.query.filter_by(quote_id=quote.id).first()
    if case is None:
        case = Case(quote_id=quote.id, kind=values["kind"], channel="asistente", product_id=product and product.get("program_id"), platform=values["platform"], submission_key=submission_key(nonce))
        db.session.add(case)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            case = Case.query.filter_by(quote_id=quote.id).one()
    if created:
        deliver_quote(quote, send_configured_email)
    return case


# --- Panel -------------------------------------------------------------------

def advisors(permission):
    """Usuarios activos cuyo rol les permite atender este tipo de solicitud."""
    import json
    from enterprise_security import EnterpriseRole, EnterpriseUserRole
    rows = db.session.query(User, EnterpriseRole.permissions).join(EnterpriseUserRole, EnterpriseUserRole.user_id == User.id).join(EnterpriseRole, EnterpriseRole.slug == EnterpriseUserRole.role_slug).filter(
        User.is_active_admin.is_(True), EnterpriseUserRole.active.is_(True)).order_by(User.name)
    return list({user.id: user for user, granted in rows if {"*", permission} & set(json.loads(granted))}.values())


def parse_day(value):
    try:
        return date.fromisoformat(value or "")
    except ValueError:
        return None


def filtered(model, link, states, closed, permission):
    """Lista filtrada por producto, fecha, canal, responsable y estado, con los pendientes primero."""
    args = request.args
    query = db.session.query(model, Case).outerjoin(Case, link == model.id)
    if model is ServiceRequest:
        query = query.filter(ServiceRequest.deleted_at.is_(None))
    chosen = {key: args.get(key, "")[:40] for key in ("estado", "canal", "producto", "responsable", "desde", "hasta", "vista")}
    if chosen["estado"] in states:
        query = query.filter(model.status == chosen["estado"])
    if chosen["canal"] in CHANNELS:
        query = query.filter(Case.channel == "asistente" if chosen["canal"] == "asistente" else db.or_(Case.id.is_(None), Case.channel == "web"))
    if chosen["producto"].isdigit():
        product = db.session.get(Program, int(chosen["producto"][:9]))
        if product:
            # Los registros anteriores solo guardaron el nombre del producto como texto.
            name = "%" + product.name.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            query = query.filter(db.or_(Case.product_id == product.id, db.and_(Case.product_id.is_(None), model.requested_service.ilike(name, escape="\\"))))
    if chosen["responsable"] == "nadie":
        query = query.filter(db.or_(Case.id.is_(None), Case.assignee_id.is_(None)))
    elif chosen["responsable"].isdigit():
        query = query.filter(Case.assignee_id == int(chosen["responsable"][:9]))
    start, end = parse_day(chosen["desde"]), parse_day(chosen["hasta"])
    if start:
        query = query.filter(model.created_at >= datetime.combine(start, datetime.min.time()))
    if end:
        query = query.filter(model.created_at < datetime.combine(end + timedelta(days=1), datetime.min.time()))
    first = "RECIBIDA" if model is QuoteRequest else "recibida"
    late, today = utc_now().replace(tzinfo=None) - timedelta(hours=LATE_HOURS), date.today()
    unattended = db.and_(model.status == first, model.created_at < late)
    due = db.and_(Case.next_follow_up <= today, model.status.not_in(closed))
    if chosen["vista"] == "sin-atender":
        query = query.filter(unattended)
    elif chosen["vista"] == "seguimiento":
        query = query.filter(due)
    base = db.session.query(db.func.count(model.id)).select_from(model).outerjoin(Case, link == model.id)
    if model is ServiceRequest:
        base = base.filter(ServiceRequest.deleted_at.is_(None))
    page = min(10000, max(1, args.get("page", 1, type=int)))
    rows = query.order_by(model.id.desc()).offset((page - 1) * 30).limit(31).all()
    return dict(rows=rows[:30], page=page, more=len(rows) > 30, chosen=chosen, states=states, channels=CHANNELS, advisors=advisors(permission), programs=Program.query.filter_by(deleted_at=None).order_by(Program.name).all(),
                names={user.id: user.name for user in User.query}, today=today,
                totals=dict(abiertas=base.filter(model.status.not_in(closed)).scalar(), sin_atender=base.filter(unattended).scalar(), seguimiento=base.filter(due).scalar()),
                questions=AssistantQuestion.query.filter_by(resolved=False).order_by(AssistantQuestion.times.desc(), AssistantQuestion.last_at.desc()).limit(6).all())


def quote_list():
    return filtered(QuoteRequest, Case.quote_id, {state: state.replace("_", " ").capitalize() for state in sorted(STATES)}, ["CERRADA"], "quotes.write")


def support_list():
    return dict(filtered(ServiceRequest, Case.service_request_id, SUPPORT_STATES, ["resuelta", "cerrada"], "support.write"), number=support_number)


def case_for(kind, identifier, create=False):
    column = Case.quote_id if kind == "cotizacion" else Case.service_request_id
    case = Case.query.filter(column == identifier).first()
    if case is None and create:
        case = Case(kind=kind, channel="web", **{column.key: identifier})
        db.session.add(case)
        db.session.flush()
    return case


def case_context(kind, identifier):
    case = case_for(kind, identifier)
    notes = CaseNote.query.filter_by(case_id=case.id).order_by(CaseNote.id.desc()).all() if case else []
    return dict(case=case, case_kind=kind, case_id=identifier, notes=notes, advisors=advisors("quotes.write" if kind == "cotizacion" else "support.write"), names={user.id: user.name for user in User.query},
                case_product=db.session.get(Program, case.product_id) if case and case.product_id else None, channels=CHANNELS, platforms=PLATFORMS)


def update_case(kind, identifier):
    """Asignación, próximo seguimiento y nota interna. La auditoría del panel registra quién lo cambió."""
    case = case_for(kind, identifier, create=True)
    chosen = request.form.get("assignee_id", "")
    allowed = {str(user.id) for user in advisors("quotes.write" if kind == "cotizacion" else "support.write")}
    if chosen and chosen not in allowed:
        abort(422)
    day = request.form.get("next_follow_up", "").strip()
    if day and parse_day(day) is None:
        abort(422)
    note = request.form.get("note", "").strip()
    if len(note) > 3000:
        abort(422)
    case.assignee_id = int(chosen) if chosen else None
    case.next_follow_up = parse_day(day)
    if note:
        db.session.add(CaseNote(case_id=case.id, user_id=current_user.id, text=note))
    return case


def register_cases(app):
    bp = Blueprint("cases", __name__)

    @bp.post("/asistente/solicitud")
    def submit():
        from assistant import products
        nonce = request.form.get("nonce", "")
        if not nonce or nonce not in (session.get("assistant_nonces") or []):
            return jsonify(error="El formulario caducó. Vuelve a abrirlo; tus datos siguen en pantalla.", expired=True), 409
        key = submission_key(nonce)
        existing = Case.query.filter_by(submission_key=key).first()
        if existing:
            return jsonify(outcome(existing)), 200, {"Cache-Control": "no-store"}
        values, product, errors = read_form(products())
        if request.form.get("website"):
            return jsonify(error="No se pudo procesar la solicitud."), 422
        if errors:
            return jsonify(error="Revisa los campos marcados.", errors=errors), 422
        if request.form.get("step") != "confirmar":
            review = [("Solicitud", KINDS[values["kind"]]), ("Programa", product["name"] if product else "Sin elegir"), ("Equipo", PLATFORMS[values["platform"]] if values["platform"] else "Sin indicar"), ("Necesidad", values["need"]),
                      ("Conversación", values["summary"]), ("Nombre", values["name"]), ("Empresa", values["company"]), ("Teléfono", values["phone"]), ("Correo", values["email"]), ("Presupuesto", values["budget"])]
            return jsonify(review=[dict(label=label, value=value) for label, value in review if value]), 200, {"Cache-Control": "no-store"}
        needed = {"accepted_privacy": "Acepta la Política de Privacidad para continuar."}
        if values["kind"] == "soporte":
            needed.update(accepted_contact="Autoriza que soporte te contacte.", confirmed_accuracy="Confirma que los datos son correctos.")
        missing = {name: text for name, text in needed.items() if request.form.get(name) != "on"}
        if missing:
            return jsonify(error=next(iter(missing.values())), errors=missing), 422
        try:
            if not rate_limit("assistant-request", 5, 600):
                return jsonify(error="Has enviado varias solicitudes. Espera diez minutos."), 429, {"Retry-After": "600"}
            case = save_support(values, product, key) if values["kind"] == "soporte" else save_quote(values, product, nonce)
        except IntegrityError:
            db.session.rollback()
            case = Case.query.filter_by(submission_key=key).first()
            if case is None:
                return jsonify(error="No pudimos guardar la solicitud. Inténtalo de nuevo: no se duplicará."), 503
        except SQLAlchemyError:
            db.session.rollback()
            current_app.logger.warning("assistant_request_failed")
            return jsonify(error="No pudimos guardar la solicitud. Inténtalo de nuevo: no se duplicará."), 503
        if case.service_request_id and case.mail_status == "PENDIENTE":
            notify_support(case)
        return jsonify(outcome(case)), 200, {"Cache-Control": "no-store"}

    @bp.post("/admin/cotizaciones/<int:identifier>/seguimiento")
    @login_required
    def follow_quote(identifier):
        quote = db.get_or_404(QuoteRequest, identifier)
        case = update_case("cotizacion", identifier)
        if request.form.get("close") == "on":
            quote.status, case.closed_at = "CERRADA", utc_now()
        db.session.commit()
        flash("Seguimiento guardado.", "success")
        return redirect(url_for("quotes.admin_detail", quote_id=identifier))

    @bp.route("/admin/service-requests/<int:identifier>", methods=["GET", "POST"])
    @login_required
    def support_detail(identifier):
        item = db.get_or_404(ServiceRequest, identifier)
        if item.deleted_at:
            abort(404)
        if request.method == "POST":
            state = request.form.get("status", "")
            if state not in SUPPORT_STATES:
                abort(422)
            case = update_case("soporte", identifier)
            item.status = state
            case.closed_at = (case.closed_at or utc_now()) if state in ("resuelta", "cerrada") else None
            db.session.commit()
            flash("Caso actualizado.", "success")
            return redirect(url_for("cases.support_detail", identifier=identifier))
        return render_template("admin/service-request.html", item=item, number=support_number(item), states=SUPPORT_STATES, mail_limit=MAIL_LIMIT, **case_context("soporte", identifier))

    @bp.post("/admin/service-requests/<int:identifier>/correo")
    @login_required
    def retry_support(identifier):
        case = Case.query.filter_by(service_request_id=identifier).first_or_404()
        flash("Aviso enviado al buzón de soporte." if notify_support(case) else "El aviso no salió. La solicitud sigue guardada.", "success" if case.mail_status == "ENVIADO" else "danger")
        return redirect(url_for("cases.support_detail", identifier=identifier))

    @app.cli.command("soporte-reintentar")
    @click.option("--limit", default=20, type=click.IntRange(1, 100))
    def retry_pending(limit):
        """Reintenta los avisos de soporte pendientes o fallidos."""
        rows = Case.query.filter(Case.mail_status.in_(["PENDIENTE", "FALLIDO"]), Case.mail_attempts < MAIL_LIMIT).order_by(Case.id).limit(limit).all()
        click.echo(f"Enviados: {sum(notify_support(case) for case in rows)} de {len(rows)}.")

    app.register_blueprint(bp)
