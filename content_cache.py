"""Memoria breve del contenido público: evita repetir viajes a la base de datos en cada visita.

Solo actúa en visitas GET fuera del panel, las descargas y las firmas, y en las preguntas al asistente. Se vacía al guardar cualquier
contenido y caduca sola, por si alguien edita la base directamente.
"""
import os
import threading
import time

from flask import current_app, has_request_context, request
from sqlalchemy import event
from sqlalchemy.orm import Session
from sqlalchemy.orm.loading import merge_frozen_result

from extensions import db

CHAT_PATH = "/asistente/responder"
LIVE_PATHS = ("/admin", "/descargar", "/suite/version", "/firmar", "/verificar", "/health")
MAX_ENTRIES = 500
_lock = threading.Lock()
_entries = {}
_generation = 0


def default_seconds(database_url):
    """Con varios procesos, vaciar la memoria solo afecta al propio: allí debe caducar antes."""
    chosen = os.getenv("CONTENT_CACHE_SECONDS", "").strip()
    if chosen.isdigit():
        return int(chosen)
    if not database_url.startswith("postgresql"):
        return 0
    return 600 if int(os.getenv("WEB_CONCURRENCY") or 1) == 1 else 30


def content_models():
    from enterprise_catalog import ProductOffer, ProductProfile, ProductRelease
    from enterprise_content import ProductManual
    from enterprise_media import ProductImage
    from knowledge_base import KnowledgeItem, ManualPage
    from models import FAQ, AboutSection, AndroidAppVersion, CEOProfile, HeroSection, Manual, Plan, PortfolioProject, Program, Service, SiteSettings, SocialLink, Testimonial
    from site_content import SiteText
    return {ProductOffer, ProductProfile, ProductRelease, ProductManual, ProductImage, FAQ, AboutSection, AndroidAppVersion, CEOProfile, HeroSection,
            Manual, Plan, PortfolioProject, Program, Service, SiteSettings, SocialLink, Testimonial, SiteText, KnowledgeItem, ManualPage}


def clear():
    global _generation
    with _lock:
        _generation += 1
        _entries.clear()


def _cacheable(state, models):
    if not has_request_context() or (request.method != "GET" and request.path != CHAT_PATH) or request.path.startswith(LIVE_PATHS):
        return False
    if not state.is_select or state.is_column_load or state.session.new or state.session.dirty or state.session.deleted:
        return False
    mappers = state.all_mappers
    return bool(mappers) and all(m.class_ in models for m in mappers) and state.statement._for_update_arg is None


def _key(state):
    cache_key = state.statement._generate_cache_key()
    if cache_key is None:
        return None
    return (id(state.session.get_bind()), cache_key.key, repr([p.effective_value for p in cache_key.bindparams]), repr(state.parameters))


def _detached(state, frozen):
    """Copia ajena a la visita que la creó: no caduca ni se comparte con otra sesión."""
    scratch = Session(state.session.get_bind())
    try:
        copy = merge_frozen_result(scratch, state.statement, frozen, load=False)().freeze()
        scratch.expunge_all()
        return copy
    finally:
        scratch.close()


def register_content_cache(app):
    app.config.setdefault("CONTENT_CACHE_SECONDS", default_seconds(app.config["SQLALCHEMY_DATABASE_URI"]))
    models = content_models()
    tables = {model.__table__ for model in models}
    if getattr(register_content_cache, "ready", False):
        return
    register_content_cache.ready = True

    @event.listens_for(db.session, "do_orm_execute")
    def read(state):
        if state.is_insert or state.is_update or state.is_delete:
            # El límite de consultas también escribe; solo un cambio de contenido vacía la memoria.
            if getattr(state.statement, "table", None) in tables:
                state.session.info["content_changed"] = True
            return None
        seconds = current_app.config.get("CONTENT_CACHE_SECONDS", 0)
        if not seconds or not _cacheable(state, models):
            return None
        key = _key(state)
        if key is None:
            return None
        with _lock:
            entry, generation = _entries.get(key), _generation
        if entry and entry[0] > time.monotonic():
            return merge_frozen_result(state.session, state.statement, entry[1], load=False)()
        frozen = state.invoke_statement().freeze()
        copy = _detached(state, frozen)
        with _lock:
            # Si alguien guardó mientras se leía, este resultado ya puede ser antiguo.
            if generation == _generation:
                if len(_entries) >= MAX_ENTRIES:
                    _entries.clear()
                _entries[key] = (time.monotonic() + seconds, copy)
        return frozen()

    @event.listens_for(db.session, "after_flush")
    def notice(session, _context):
        if any(type(item) in models for group in (session.new, session.dirty, session.deleted) for item in group):
            session.info["content_changed"] = True

    @event.listens_for(db.session, "after_commit")
    def forget(session):
        if session.info.pop("content_changed", False):
            clear()

    @event.listens_for(db.session, "after_rollback")
    def discard(session):
        session.info.pop("content_changed", None)
