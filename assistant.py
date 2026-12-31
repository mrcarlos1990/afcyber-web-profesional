"""Public, deterministic knowledge retrieval. No remote AI or private records."""

import json
import re
import time
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

from flask import Blueprint, jsonify, render_template, request, session, url_for

from models import FAQ, Plan, Program, Service, SiteSettings


ROOT = Path(__file__).resolve().parent
FALLBACK = (
    "No tengo información suficiente para responder con precisión. "
    "Puedo ayudarte a solicitar una cotización o comunicarte con un asesor de AFCyber Solutions."
)
STATE_SECONDS = 1800
STATUSES = {"DISPONIBLE", "EN_DESARROLLO", "PROXIMAMENTE", "NO_CONFIRMADO"}


def normalize(value):
    return re.sub(
        r"[^a-z0-9]+",
        " ",
        "".join(
            char
            for char in unicodedata.normalize("NFKD", value.lower())
            if not unicodedata.combining(char)
        ),
    ).strip()


def products():
    """One managed catalog with legacy fallback until explicitly imported by an administrator."""
    from enterprise_catalog import catalog_products
    return catalog_products()


def service_groups():
    return json.loads((ROOT / "static/data/service-groups.json").read_text(encoding="utf-8"))


def knowledge():
    company = json.loads((ROOT / "static/data/company.json").read_text(encoding="utf-8"))
    settings = SiteSettings.query.first()
    services = [
        dict(
            id=service.id,
            name=service.name,
            description=service.description,
            url="/servicios",
            sources=["Catálogo público de servicios"],
        )
        for service in Service.query.filter_by(is_active=True).order_by(Service.position, Service.id)
    ]
    services += [
        dict(
            id=group["id"],
            name=group["name"],
            description=group["description"],
            url=group["source"],
            sources=[group["source"]],
        )
        for group in service_groups()
    ]
    faqs = [
        dict(question=faq.question, answer=faq.answer, url="/preguntas-frecuentes")
        for faq in FAQ.query.filter_by(is_active=True).order_by(FAQ.position, FAQ.id)
    ]
    plans = [
        dict(
            name=plan.name,
            description=plan.description,
            features=plan.features.splitlines(),
            price=plan.price,
        )
        for plan in Plan.query.filter_by(is_active=True).order_by(Plan.position)
    ]
    public_facts = company.get("public_facts", {})
    return dict(
        company=dict(
            name=company["name"],
            description=company["summary"],
            who=company["who"],
            mission=company["mission"],
            vision=company["vision"],
            values=[value["name"] for value in company["values"]],
            quality=company["quality"],
            location=settings.address if settings else "San Cristóbal, República Dominicana",
            history=public_facts.get("history"),
            published_hours=public_facts.get("published_hours"),
            contacts=company["contacts"],
            founder=public_facts.get("founder"),
            phone=public_facts.get("phone"),
            website="https://" + company["domain"] + "/",
            source="/nosotros",
        ),
        products=products(),
        services=services,
        faqs=faqs,
        plans=plans,
    )


TOPIC_WORDS = {"camaras": "cctv", "videovigilancia": "cctv", "seguridad": "ciberseguridad", "reparacion": "mantenimiento", "soporte": "mantenimiento", "programacion": "software", "paginas": "web"}
IGNORED = {"de", "la", "el", "los", "las", "un", "una", "que", "para", "y", "con", "necesito", "servicio", "servicios", "como", "por", "en", "del", "se", "mi", "tengo", "quiero", "sistema", "empresa", "negocio"}


def service_named(query):
    """Verdadero si la consulta es, casi entera, el nombre de un servicio publicado."""
    terms = set(query.split()) - IGNORED
    return len(terms) > 1 and any(terms <= set(normalize(service["name"] + " " + service["description"]).split()) for service in knowledge()["services"])


def company_answer(query):
    """Empresa, servicios y preguntas generales. query ya viene normalizada."""
    kb = knowledge()
    company = kb["company"]
    about = [dict(label="Sobre AFCyber Solutions", url=company["source"])]
    topics = [
        (r"\bmision\b", company["mission"]),
        (r"\bvision\b", company["vision"]),
        (r"\bvalores\b", ", ".join(company["values"])),
        (r"politica de calidad|^calidad$", "\n".join(company["quality"])),
        (r"\bhistoria de (la empresa|afcyber)|^historia$", company["history"] or "No hay una historia cronológica publicada."),
        (r"\bhorarios?\b", company["published_hours"] or "No hay un horario publicado confirmado. Contacta con un asesor."),
        (r"\bfundador\b|\bceo\b|\bdueno\b", (company["founder"] or "No confirmado") + ", fundador y CEO de AFCyber Solutions."),
        (r"\bubicacion\b|donde (estan|quedan|se encuentran)( ubicados| ustedes)?$|direccion (de la empresa|de afcyber|fisica)|^direccion$|donde queda (la empresa|afcyber|la oficina)", company["location"]),
        (r"conocer afcyber|(sobre|acerca de) (la empresa|afcyber)|quienes (son|somos)|^(empresa|afcyber|afcyber solutions)$", "\n".join(company["who"])),
    ]
    for pattern, text in topics:
        if re.search(pattern, query):
            return dict(text=text, sources=about)
    if re.search(r"\b(contactos?|telefono de (la empresa|ustedes|contacto)|correo de (contacto|la empresa|ustedes)|su (numero|correo|telefono|whatsapp))\b", query):
        return dict(text="Contactos públicos: " + "; ".join(contact["name"] + ": " + contact["email"] for contact in company["contacts"]) + ". WhatsApp: "
                    + (company["phone"] or "consulta la página de contacto"), sources=[dict(label="Contacto", url="/contacto")])
    terms = set(query.split()) - IGNORED
    terms |= {TOPIC_WORDS[key] for key in terms & set(TOPIC_WORDS)}
    ranked = []
    for service in kb["services"]:
        title = set(normalize(service["name"]).split()) - IGNORED
        words = title | set(normalize(service["description"]).split()) - IGNORED
        fuzzy = max((SequenceMatcher(None, term, word).ratio() for term in terms for word in title if len(term) > 5 and len(word) > 5), default=0)
        score = len(terms & words)
        # Una palabra suelta de la descripción no convierte una duda técnica en un servicio.
        if terms & title or fuzzy >= 0.88 or (score >= 2 and score >= len(terms) * 0.5):
            ranked.append((score + fuzzy, service))
    if ranked or query in {"servicios", "nuestros servicios", "ver servicios"}:
        services = [service for _, service in sorted(ranked, key=lambda pair: -pair[0])[:3]] if ranked else kb["services"]
        return dict(text="Estos servicios publicados se relacionan con tu consulta. Podemos evaluar tu caso con una cotización.", services=services, sources=[dict(label="Servicios", url="/servicios")])
    for faq in kb["faqs"]:
        question = normalize(faq["question"])
        if SequenceMatcher(None, query, question).ratio() >= 0.75 or len(terms & (set(question.split()) - IGNORED)) >= 3:
            return dict(text=faq["answer"], sources=[dict(label="Preguntas frecuentes", url=faq["url"])])
    return None


def respond(message, context=None):
    """Respuesta suelta, sin sesión. context admite el id del producto en curso."""
    from assistant_engine import Conversation
    return Conversation({"product": context[0]} if context else None).handle(message)


def register_assistant(app, rate_limit):
    blueprint = Blueprint("assistant", __name__)

    @app.context_processor
    def shared_products():
        return {"public_products": products(), "public_service_groups": service_groups()}

    @blueprint.get("/productos/<product_id>")
    def product_detail(product_id):
        from flask import abort

        product = next((item for item in products() if item["id"] == product_id), None)
        if not product:
            abort(404)
        return render_template(
            "public/product-detail.html",
            product=product,
            page_title=product["name"] + " | AFCyber Solutions",
        )

    @blueprint.post("/asistente/responder")
    def reply():
        if not rate_limit("assistant", 30, 60):
            return jsonify(error="Has enviado muchas preguntas. Espera un minuto."), 429, {"Retry-After": "60"}
        message, action = request.form.get("message", "").strip(), request.form.get("action", "").strip()
        if (not message and not action) or len(message) > 600 or len(action) > 240:
            return jsonify(error="Escribe entre 1 y 600 caracteres."), 422
        from assistant_engine import Conversation
        from enterprise_downloads import device_from
        from knowledge_base import remember_question

        saved = session.get("assistant_state") or {}
        fresh = time.time() - saved.get("at", 0) < STATE_SECONDS
        talk = Conversation(saved if fresh else None, device_from(request.headers.get("User-Agent")), request.form.get("page", "")[:300])
        response = talk.handle(message, action)
        if talk.unanswered and message:
            remember_question(message, talk.product and talk.product.get("program_id"))
        if response.get("form"):
            from assistant_cases import new_nonce
            response["form"]["nonce"] = new_nonce()
        session["assistant_state"] = dict(talk.state, at=int(time.time()))
        return jsonify(response), 200, {"Cache-Control": "no-store"}

    @blueprint.get("/asistente/catalogo")
    def catalog():
        if not rate_limit("assistant-catalog", 30, 60):
            return jsonify(error="Espera un minuto."), 429
        product_list = products()
        return jsonify(products=product_list, categories=sorted({product["category"] for product in product_list}))

    app.register_blueprint(blueprint)
