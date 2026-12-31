"""Conocimiento por función del asistente: fichas editables, índice de manuales y lagunas.

El asistente solo recibe lo que devuelve public_items(): fichas publicadas cuya fuente sigue siendo
pública y no ha cambiado desde la última revisión.
"""
import csv
import hashlib
import io
import re
from datetime import date, timedelta

from flask import Blueprint, Response, abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from extensions import db
from models import Manual, Program, utc_now

STATUSES = {"verificada": "Explicación verificada", "faltan_pasos": "Faltan pasos", "pendiente": "Pendiente de confirmar"}
PLATFORMS = {"": "Todas", "windows": "Windows", "android": "Android"}
QUESTION_DAYS = 90


class KnowledgeItem(db.Model):
    __tablename__ = "enterprise_knowledge"
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("program.id"), nullable=False, index=True)
    module = db.Column(db.String(120), nullable=False)
    name = db.Column(db.String(160), nullable=False)
    platform = db.Column(db.String(20), nullable=False, default="", server_default="")
    version = db.Column(db.String(60), nullable=False, default="", server_default="")
    synonyms = db.Column(db.Text, nullable=False, default="", server_default="")
    summary = db.Column(db.Text, nullable=False, default="", server_default="")
    requirements = db.Column(db.Text, nullable=False, default="", server_default="")
    permissions = db.Column(db.Text, nullable=False, default="", server_default="")
    steps = db.Column(db.Text, nullable=False, default="", server_default="")
    result = db.Column(db.Text, nullable=False, default="", server_default="")
    example = db.Column(db.Text, nullable=False, default="", server_default="")
    # Una línea por caso: «problema | solución».
    troubles = db.Column(db.Text, nullable=False, default="", server_default="")
    # Sin manual, la fuente es la ficha pública del producto.
    manual_id = db.Column(db.Integer, db.ForeignKey("manual.id"), index=True)
    source_page = db.Column(db.Integer)
    source_section = db.Column(db.String(160), nullable=False, default="", server_default="")
    source_print = db.Column(db.String(64), nullable=False, default="", server_default="")
    status = db.Column(db.String(20), nullable=False, default="pendiente", server_default="pendiente")
    published = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    position = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    reviewed_on = db.Column(db.Date)
    updated_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    updated_at = db.Column(db.DateTime, nullable=False, default=utc_now, onupdate=utc_now)
    __table_args__ = (
        db.UniqueConstraint("product_id", "platform", "version", "name", name="uq_enterprise_knowledge_function"),
        db.CheckConstraint("status IN ('verificada','faltan_pasos','pendiente')", name="ck_enterprise_knowledge_status"),
    )


class ManualPage(db.Model):
    __tablename__ = "enterprise_manual_page"
    manual_id = db.Column(db.Integer, db.ForeignKey("manual.id"), primary_key=True)
    page = db.Column(db.Integer, primary_key=True)
    manual_sha256 = db.Column(db.String(64), nullable=False)
    text = db.Column(db.Text, nullable=False, default="")
    fingerprint = db.Column(db.String(64), nullable=False)
    # «revisar» nunca llega al público: necesita que alguien transcriba y apruebe la página.
    status = db.Column(db.String(20), nullable=False, default="ok")
    __table_args__ = (db.CheckConstraint("status IN ('ok','revisar','aprobada')", name="ck_enterprise_manual_page_status"),)


class AssistantQuestion(db.Model):
    """Consulta sin respuesta, sin datos de quien la hizo y con caducidad."""
    __tablename__ = "enterprise_assistant_question"
    id = db.Column(db.Integer, primary_key=True)
    text_key = db.Column(db.String(64), nullable=False, unique=True)
    text = db.Column(db.String(160), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey("program.id"))
    times = db.Column(db.Integer, nullable=False, default=1)
    resolved = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    last_at = db.Column(db.DateTime, nullable=False, default=utc_now, index=True)


def lines(value):
    return [row.strip() for row in (value or "").splitlines() if row.strip()]


# --- Índice de manuales ------------------------------------------------------

def extract_pages(path):
    """Texto de cada página del PDF; lista vacía si no se puede leer."""
    from pypdf import PdfReader
    try:
        return [clean_page(page.extract_text() or "") for page in PdfReader(str(path)).pages]
    except Exception:
        return []


def clean_page(text):
    text = re.sub(r"[ \t\u00a0\uf000-\uf8ff]+", " ", text.replace("\x00", ""))
    kept = [row.strip() for row in text.splitlines()]
    kept = [row for row in kept if row and not re.fullmatch(r"(?:Página )?\d+(?: ?(?:/|de) ?\d+)?", row) and not re.search(r"Página \d+ de \d+$", row)]
    return "\n".join(kept)[:20000]


def page_print(text):
    return hashlib.sha256(re.sub(r"\W+", " ", text.lower()).strip().encode()).hexdigest()


def page_quality(text):
    letters = sum(char.isalpha() for char in text)
    return "ok" if letters >= 40 and letters >= len(text) * 0.5 else "revisar"


def index_manual(manual, path=None):
    """Indexa el PDF vigente. Una ficha se conserva solo si su página dice lo mismo que al revisarla."""
    if not manual.file_path or not manual.sha256:
        ManualPage.query.filter_by(manual_id=manual.id).delete()
        return 0
    if path is None:
        from app import private_path
        path = private_path(manual.file_path)
    current = {row.page: row for row in ManualPage.query.filter_by(manual_id=manual.id)}
    if current and all(row.manual_sha256 == manual.sha256 for row in current.values()):
        return len(current)
    pages = extract_pages(path) or [""]
    for row in current.values():
        db.session.delete(row)
    db.session.flush()
    places = {}
    for number, text in enumerate(pages, 1):
        quality = page_quality(text)
        places.setdefault(page_print(text), number)
        db.session.add(ManualPage(manual_id=manual.id, page=number, manual_sha256=manual.sha256, text=text, fingerprint=page_print(text), status=quality))
    for item in KnowledgeItem.query.filter_by(manual_id=manual.id):
        if item.source_print in places:
            item.source_page = places[item.source_print]
    db.session.flush()
    return len(pages)


def refresh_manual_index(manual_id):
    """Para el panel: un fallo al leer el PDF no debe impedir guardar el manual."""
    try:
        count = index_manual(db.session.get(Manual, manual_id))
        db.session.commit()
        return count
    except Exception:
        db.session.rollback()
        current_app.logger.warning("manual_index_failed manual=%s", manual_id)
        return 0


def manual_is_public(manual):
    return bool(manual and manual.is_active and manual.status == "publicado" and manual.deleted_at is None)


def readable_pages(manual):
    """Páginas del manual vigente que se pueden mostrar o citar."""
    if not manual_is_public(manual):
        return []
    return ManualPage.query.filter(ManualPage.manual_id == manual.id, ManualPage.manual_sha256 == manual.sha256, ManualPage.status != "revisar").order_by(ManualPage.page).all()


# --- Lectura pública ---------------------------------------------------------

def source_state(item, manuals, prints):
    """«vigente», «cambiada» o «retirada»."""
    if item.manual_id is None:
        return "vigente"
    manual = manuals.get(item.manual_id)
    if not manual_is_public(manual):
        return "retirada"
    return "vigente" if item.source_print and prints.get((item.manual_id, item.source_page)) == item.source_print else "cambiada"


def source_maps(items):
    ids = sorted({item.manual_id for item in items if item.manual_id})
    if not ids:
        return {}, {}
    manuals = {row.id: row for row in Manual.query.filter(Manual.id.in_(ids))}
    prints = {(row.manual_id, row.page): row.fingerprint for row in ManualPage.query.filter(ManualPage.manual_id.in_(ids), ManualPage.status != "revisar")
              if row.manual_id in manuals and row.manual_sha256 == manuals[row.manual_id].sha256}
    return manuals, prints


def as_dict(item, manual):
    return {
        "id": item.id, "product_id": item.product_id, "module": item.module, "name": item.name, "platform": item.platform, "version": item.version,
        "synonyms": lines(item.synonyms), "summary": item.summary, "requirements": item.requirements, "permissions": item.permissions, "steps": lines(item.steps),
        "result": item.result, "example": item.example, "troubles": [tuple(part.strip() for part in row.split("|", 1)) for row in lines(item.troubles) if "|" in row],
        "status": item.status, "reviewed_on": item.reviewed_on, "position": item.position,
        "source": {"label": manual.title + (f", página {item.source_page}" if item.source_page else ""), "url": url_for("manual_detail", slug=manual.slug) + (f"#pagina-{item.source_page}" if item.source_page else ""),
                   "section": item.source_section, "version": manual.version} if manual else None,
    }


def public_items(products):
    """Fichas que el asistente puede usar. products: catálogo público ya filtrado."""
    known = {product["program_id"]: product for product in products if product.get("program_id")}
    rows = KnowledgeItem.query.filter(KnowledgeItem.product_id.in_(sorted(known)), KnowledgeItem.published.is_(True)).order_by(
        KnowledgeItem.product_id, KnowledgeItem.position, KnowledgeItem.id).all() if known else []
    manuals, prints = source_maps(rows)
    result = [as_dict(row, manuals.get(row.manual_id)) for row in rows if source_state(row, manuals, prints) == "vigente"]
    documented = {row.product_id for row in rows}
    # Un producto recién publicado tiene índice desde el primer día, a partir de su propia ficha.
    for identifier, product in known.items():
        if identifier in documented:
            continue
        for number, feature in enumerate(product.get("features") or []):
            result.append({"id": -(identifier * 1000 + number), "product_id": identifier, "module": "Funciones publicadas", "name": feature, "platform": "", "version": "", "synonyms": [], "summary": "",
                           "requirements": "", "permissions": "", "steps": [], "result": "", "example": "", "troubles": [], "status": "faltan_pasos", "reviewed_on": None,
                           "position": number, "source": None})
    return result


def manual_passages(products):
    """Páginas públicas de los manuales relacionados, para responder con cita cuando no hay ficha."""
    slugs = {manual["url"].rsplit("/", 1)[-1]: product["program_id"] for product in products for manual in product.get("manuals", []) if product.get("program_id")}
    if not slugs:
        return []
    manuals = {row.id: row for row in Manual.query.filter(Manual.slug.in_(sorted(slugs))) if manual_is_public(row)}
    if not manuals:
        return []
    rows = ManualPage.query.filter(ManualPage.manual_id.in_(sorted(manuals)), ManualPage.status != "revisar").order_by(ManualPage.manual_id, ManualPage.page).all()
    return [{"product_id": slugs[manuals[row.manual_id].slug], "page": row.page, "text": row.text, "title": manuals[row.manual_id].title,
             "url": url_for("manual_detail", slug=manuals[row.manual_id].slug) + f"#pagina-{row.page}"} for row in rows if row.manual_sha256 == manuals[row.manual_id].sha256]


def redact(message):
    """Deja la pregunta y quita lo que podría identificar a alguien."""
    text = re.sub(r"\S*@\S*|https?://\S+|www\.\S+", "[dato]", message)
    text = re.sub(r"[+(]?\d[\d\s().-]{4,}\d|\b\w*\d{4,}\w*\b", "[dato]", text)
    text = re.sub(r"\b((?i:me llamo|mi nombre es|soy|cliente|a nombre de))\s+(?:[A-ZÁÉÍÓÚÑ][\wáéíóúñ]+\s*){1,4}", r"\1 [dato] ", text)
    return re.sub(r"\s+", " ", text).strip()[:160]


def remember_question(message, product_id=None):
    text = redact(message)
    if len(re.findall(r"[^\W\d_]{3,}", text)) < 2:
        return
    key = hashlib.sha256((re.sub(r"\W+", " ", text.lower()).strip() + f":{product_id or 0}").encode()).hexdigest()
    now = utc_now()
    try:
        AssistantQuestion.query.filter(AssistantQuestion.last_at < now - timedelta(days=QUESTION_DAYS)).delete()
        row = AssistantQuestion.query.filter_by(text_key=key).first()
        if row:
            row.times += 1
            row.last_at = now
            row.resolved = False
        else:
            db.session.add(AssistantQuestion(text_key=key, text=text, product_id=product_id, last_at=now))
        db.session.commit()
    except Exception:
        db.session.rollback()


# --- Panel -------------------------------------------------------------------

TEXT_LIMITS = {"module": 120, "name": 160, "version": 60, "synonyms": 2000, "summary": 2000, "requirements": 1500, "permissions": 600, "steps": 6000,
               "result": 1500, "example": 2000, "troubles": 4000, "source_section": 160}


def coverage():
    """Una fila por función, con el estado que de verdad recibe el visitante."""
    rows = KnowledgeItem.query.join(Program, Program.id == KnowledgeItem.product_id).filter(Program.deleted_at.is_(None)).order_by(Program.name, KnowledgeItem.position, KnowledgeItem.id).all()
    names = {row.id: row for row in Program.query.filter_by(deleted_at=None)}
    manuals, prints = source_maps(rows)
    result = []
    for row in rows:
        source = source_state(row, manuals, prints)
        effective = "Oculta" if not row.published else STATUSES[row.status] if source == "vigente" else "Fuente retirada" if source == "retirada" else "Fuente cambiada, revisar"
        result.append({"item": row, "product": names[row.product_id], "source": source, "state": effective, "manual": manuals.get(row.manual_id)})
    return result


def register_knowledge(app):
    bp = Blueprint("knowledge", __name__)

    @app.context_processor
    def manual_reader():
        return {"manual_pages": readable_pages}

    @bp.get("/admin/enterprise/conocimiento")
    @login_required
    def index():
        rows = coverage()
        products = sorted({row["product"].id: row["product"] for row in rows}.values(), key=lambda p: p.name)
        summary = []
        for product in products:
            own = [row for row in rows if row["product"].id == product.id]
            summary.append({"product": product, "total": len(own), **{key: sum(row["state"] == label for row in own) for key, label in STATUSES.items()},
                            "other": sum(row["state"] not in STATUSES.values() for row in own)})
        chosen, state, text = request.args.get("producto", type=int), request.args.get("estado", ""), request.args.get("q", "").strip().lower()[:80]
        shown = [row for row in rows if (not chosen or row["product"].id == chosen) and (not state or row["state"] == state)
                 and (not text or text in (row["item"].name + " " + row["item"].module + " " + row["item"].synonyms).lower())]
        public = Program.query.filter_by(deleted_at=None, status="publicado", is_active=True).order_by(Program.name).all()
        manuals = Manual.query.filter_by(deleted_at=None).order_by(Manual.title).all()
        pages = {}
        for page in ManualPage.query.order_by(ManualPage.manual_id, ManualPage.page):
            pages.setdefault(page.manual_id, []).append(page)
        return render_template("admin/knowledge.html", rows=shown, summary=summary, states=sorted({row["state"] for row in rows}), chosen=chosen, state=state, text=text,
                               empty=[p for p in public if p.id not in {row["product"].id for row in rows}], programs=public, manuals=manuals, pages=pages,
                               questions=AssistantQuestion.query.filter_by(resolved=False).order_by(AssistantQuestion.times.desc(), AssistantQuestion.last_at.desc()).limit(40).all(),
                               names={p.id: p.name for p in Program.query}, question_days=QUESTION_DAYS)

    @bp.get("/admin/enterprise/conocimiento/matriz.csv")
    @login_required
    def matrix():
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["Producto", "Plataforma", "Versión", "Módulo", "Función", "Cobertura", "Pasos", "Fuente", "Página", "Revisada"])
        safe = lambda value: "'" + value if str(value)[:1] in "=+-@" else value
        for row in coverage():
            item = row["item"]
            writer.writerow([safe(v) for v in (row["product"].name, PLATFORMS.get(item.platform, item.platform), item.version, item.module, item.name, row["state"], len(lines(item.steps)),
                             row["manual"].title if row["manual"] else "Ficha pública", item.source_page or "", item.reviewed_on or "")])
        return Response("\ufeff" + output.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=cobertura-asistente.csv"})

    def form_page(item, errors=(), values=None):
        manuals = Manual.query.filter_by(deleted_at=None).order_by(Manual.title).all()
        state = None
        if item is not None:
            maps = source_maps([item])
            state = source_state(item, *maps)
        text = ""
        if item is not None and item.manual_id and item.source_page:
            page = db.session.get(ManualPage, (item.manual_id, item.source_page))
            text = page.text if page else ""
        return render_template("admin/knowledge-form.html", item=item, values=values or {}, errors=errors, statuses=STATUSES, platforms=PLATFORMS, source_text=text, source=state, manuals=manuals,
                               programs=Program.query.filter_by(deleted_at=None).order_by(Program.name).all())

    @bp.route("/admin/enterprise/conocimiento/nueva", methods=["GET", "POST"])
    @bp.route("/admin/enterprise/conocimiento/<int:identifier>", methods=["GET", "POST"])
    @login_required
    def edit(identifier=None):
        item = db.get_or_404(KnowledgeItem, identifier) if identifier else None
        if request.method == "GET":
            return form_page(item)
        errors, data = [], {}
        for key, limit in TEXT_LIMITS.items():
            data[key] = request.form.get(key, "").replace("\r\n", "\n").strip()
            if len(data[key]) > limit:
                errors.append(f"El campo {key} supera {limit} caracteres.")
        product = db.session.get(Program, request.form.get("product_id", type=int) or 0)
        manual = db.session.get(Manual, request.form.get("manual_id", type=int) or 0)
        page = request.form.get("source_page", type=int)
        data.update(platform=request.form.get("platform", ""), status=request.form.get("status", ""), position=max(0, min(request.form.get("position", 0, type=int), 9999)),
                    published=request.form.get("published") == "on", manual_id=manual.id if manual else None, source_page=page if manual else None)
        if product is None or product.deleted_at:
            errors.append("Elige un producto.")
        if not data["module"] or not data["name"]:
            errors.append("Indica el módulo y la función.")
        if data["platform"] not in PLATFORMS or data["status"] not in STATUSES:
            errors.append("Elige una plataforma y un estado válidos.")
        if any("|" not in row for row in lines(data["troubles"])):
            errors.append("Escribe cada error como «problema | solución».")
        source = db.session.get(ManualPage, (manual.id, page)) if manual and page else None
        if manual and (source is None or source.status == "revisar" or source.manual_sha256 != manual.sha256):
            errors.append("Esa página del manual no existe o está pendiente de revisión.")
        if data["status"] == "verificada":
            if not data["steps"] and not data["summary"]:
                errors.append("Una explicación verificada necesita pasos o una descripción.")
            if data["steps"] and not manual:
                errors.append("Unos pasos verificados necesitan un manual y su página como fuente.")
            if request.form.get("reviewed") != "on":
                errors.append("Confirma que comparaste la explicación con la fuente.")
        if product and KnowledgeItem.query.filter(KnowledgeItem.product_id == product.id, KnowledgeItem.platform == data["platform"], KnowledgeItem.version == data["version"],
                                                  KnowledgeItem.name == data["name"], KnowledgeItem.id != (identifier or 0)).first():
            errors.append("Ya existe esa función para el producto, plataforma y versión.")
        if errors:
            return form_page(item, errors, request.form), 422
        if item is None:
            item = KnowledgeItem(product_id=product.id, module="", name="")
            db.session.add(item)
        for key, value in data.items():
            setattr(item, key, value)
        item.product_id = product.id
        item.source_print = source.fingerprint if source else ""
        item.updated_by = current_user.id
        if request.form.get("reviewed") == "on":
            item.reviewed_on = date.today()
        db.session.commit()
        flash("Función guardada. El asistente ya usa esta información." if item.published else "Función guardada sin publicar.", "success")
        return redirect(url_for("knowledge.index", producto=item.product_id))

    @bp.post("/admin/enterprise/conocimiento/<int:identifier>/visibilidad")
    @login_required
    def visibility(identifier):
        item = db.get_or_404(KnowledgeItem, identifier)
        item.published = not item.published
        item.updated_by = current_user.id
        db.session.commit()
        flash("Función publicada." if item.published else "Función oculta: el asistente ya no la usa.", "success")
        return redirect(url_for("knowledge.index", producto=item.product_id))

    @bp.route("/admin/enterprise/conocimiento/manual/<int:manual_id>/<int:page>", methods=["GET", "POST"])
    @login_required
    def manual_page(manual_id, page):
        row = db.get_or_404(ManualPage, (manual_id, page))
        manual = db.get_or_404(Manual, manual_id)
        if request.method == "POST":
            text = clean_page(request.form.get("text", "")[:20000])
            if len(text) < 20 or request.form.get("reviewed") != "on":
                flash("Escribe el texto de la página y confirma que coincide con el PDF.", "danger")
                return render_template("admin/knowledge-page.html", row=row, manual=manual, text=text), 422
            row.text, row.fingerprint, row.status = text, page_print(text), "aprobada"
            db.session.commit()
            flash("Página aprobada. Ya se puede citar.", "success")
            return redirect(url_for("knowledge.index") + "#manuales")
        return render_template("admin/knowledge-page.html", row=row, manual=manual, text=row.text)

    @bp.post("/admin/enterprise/conocimiento/manual/<int:manual_id>/indexar")
    @login_required
    def reindex(manual_id):
        db.get_or_404(Manual, manual_id)
        ManualPage.query.filter_by(manual_id=manual_id).update({"manual_sha256": ""})
        count = refresh_manual_index(manual_id)
        flash(f"Manual indexado: {count} páginas." if count else "No se pudo leer el PDF. Sube una copia con texto o transcribe sus páginas.", "success" if count else "danger")
        return redirect(url_for("knowledge.index") + "#manuales")

    @bp.post("/admin/enterprise/conocimiento/pregunta/<int:identifier>/resuelta")
    @login_required
    def resolve_question(identifier):
        db.get_or_404(AssistantQuestion, identifier).resolved = True
        db.session.commit()
        return redirect(url_for("knowledge.index") + "#preguntas")

    app.register_blueprint(bp)
