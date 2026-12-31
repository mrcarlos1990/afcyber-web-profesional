"""Textos públicos editables desde el panel. Un campo vacío recupera el texto original."""
from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from extensions import db
from models import utc_now

GROUPS = [
    ("Inicio: portada", [
        ("inicio.titulo", "Título principal", "Software para vender, cobrar y administrar tu negocio", 120, False),
        ("inicio.apoyo", "Frase de apoyo", "Programas para Android y Windows hechos en República Dominicana, con soporte directo de quien los desarrolla.", 260, True),
        ("inicio.boton_descargas", "Botón de descargas", "Descargar programas", 40, False),
        ("inicio.boton_cotizar", "Botón de cotización", "Solicitar cotización", 40, False),
    ]),
    ("Inicio: secciones", [
        ("inicio.productos_titulo", "Título de productos", "Programas para el trabajo de cada día", 120, False),
        ("inicio.productos_texto", "Texto de productos", "Mira cómo es cada programa, para quién sirve y qué puedes descargar hoy.", 260, True),
        ("inicio.negocios_titulo", "Título de soluciones por negocio", "Encuentra el que va con tu negocio", 120, False),
        ("inicio.servicios_titulo", "Título de servicios", "También instalamos, protegemos y desarrollamos", 120, False),
        ("inicio.servicios_texto", "Texto de servicios", "Cámaras, redes, seguridad y software a medida para el lugar donde trabajas.", 260, True),
        ("inicio.soporte_titulo", "Título de soporte", "¿Necesitas ayuda con un programa?", 120, False),
        ("inicio.soporte_texto", "Texto de soporte", "Escríbenos con el nombre del programa y la versión que usas. Así te respondemos con los pasos correctos.", 260, True),
        ("inicio.contacto_titulo", "Título de contacto", "Cuéntanos qué necesita tu negocio", 120, False),
    ]),
    ("Descargas", [
        ("descargas.titulo", "Título", "Descarga los programas de AFCyber", 120, False),
        ("descargas.texto", "Texto", "Elige tu programa y descárgalo directamente, sin registrarte. Cada archivo muestra su versión, tamaño y código de verificación.", 300, True),
        ("descargas.sin_archivo", "Aviso cuando no hay instalador", "Todavía no hay un instalador público. Escríbenos y te confirmamos la disponibilidad.", 260, True),
        ("descargas.licencia", "Aviso de licencia", "La descarga no incluye la licencia. Puedes solicitarla desde la página de cada producto.", 260, True),
    ]),
]
DEFAULTS = {key: default for _, fields in GROUPS for key, _, default, _, _ in fields}


class SiteText(db.Model):
    __tablename__ = "enterprise_site_text"
    key = db.Column(db.String(80), primary_key=True)
    value = db.Column(db.Text, nullable=False)
    updated_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)


def site_text(key):
    if not hasattr(g, "site_texts"):
        g.site_texts = {item.key: item.value for item in SiteText.query.all()}
    return g.site_texts.get(key) or DEFAULTS[key]


def register_site_content(app):
    bp = Blueprint("site_content", __name__)
    app.jinja_env.globals["texto"] = site_text

    @bp.route("/admin/enterprise/textos", methods=["GET", "POST"])
    @login_required
    def texts():
        saved = {item.key: item for item in SiteText.query.all()}
        errors = []
        if request.method == "POST":
            for _, fields in GROUPS:
                for key, label, default, limit, _ in fields:
                    value = " ".join(request.form.get(key, "").split())
                    if len(value) > limit:
                        errors.append(f"«{label}» admite hasta {limit} caracteres.")
                        continue
                    if not value or value == default:
                        if key in saved:
                            db.session.delete(saved[key])
                    elif key in saved:
                        saved[key].value, saved[key].updated_by = value, current_user.id
                    else:
                        db.session.add(SiteText(key=key, value=value, updated_by=current_user.id))
            if errors:
                db.session.rollback()
            else:
                db.session.commit()
                flash("Textos publicados.", "success")
                return redirect(url_for("site_content.texts"))
        values = request.form if errors else {key: item.value for key, item in saved.items()}
        return render_template("admin/site-texts.html", groups=GROUPS, values=values, errors=errors), 422 if errors else 200

    app.register_blueprint(bp)
