"""Carga inicial de conocimiento. La usan la migración 0013 y las pruebas; no modifica fichas existentes."""
import hashlib
import json
from datetime import date, datetime, timezone
from pathlib import Path

import sqlalchemy as sa

ROOT = Path(__file__).resolve().parent


def load(bind):
    from knowledge_base import extract_pages, page_print, page_quality
    meta = sa.MetaData()
    program, manual, item, page = [sa.Table(name, meta, autoload_with=bind) for name in ("program", "manual", "enterprise_knowledge", "enterprise_manual_page")]
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    files = {hashlib.sha256(path.read_bytes()).hexdigest(): path for path in (ROOT / "contenido/manuales").glob("*.pdf")}
    manuals, prints = {}, {}
    for row in bind.execute(sa.select(manual.c.id, manual.c.slug, manual.c.sha256).where(manual.c.deleted_at.is_(None))):
        manuals[row.slug] = row.id
        # Solo se indexa aquí el PDF idéntico al publicado; los demás se indexan desde el panel.
        if row.sha256 not in files or bind.execute(sa.select(page.c.page).where(page.c.manual_id == row.id).limit(1)).first():
            continue
        for number, text in enumerate(extract_pages(files[row.sha256]), 1):
            bind.execute(page.insert().values(manual_id=row.id, page=number, manual_sha256=row.sha256, text=text, fingerprint=page_print(text), status=page_quality(text)))
    for row in bind.execute(sa.select(page.c.manual_id, page.c.page, page.c.fingerprint)):
        prints[row.manual_id, row.page] = row.fingerprint
    products = {row.slug: row.id for row in bind.execute(sa.select(program.c.id, program.c.slug).where(program.c.deleted_at.is_(None)))}
    documented = {row.product_id for row in bind.execute(sa.select(item.c.product_id).distinct())}
    content = json.loads((ROOT / "contenido/conocimiento-inicial.json").read_text(encoding="utf-8"))
    count = 0
    for number, entry in enumerate(content["items"]):
        product, source = products.get(entry["product"]), manuals.get(entry["manual"])
        if product is None or product in documented or (entry["manual"] and (source, entry["page"]) not in prints):
            continue
        bind.execute(item.insert().values(product_id=product, module=entry["module"], name=entry["name"], platform=entry["platform"], version=entry["version"], synonyms="\n".join(entry["synonyms"]),
            summary=entry["summary"], requirements=entry["requirements"], permissions=entry["permissions"], steps="\n".join(entry["steps"]), result=entry["result"], example=entry["example"],
            troubles="\n".join(entry["troubles"]), manual_id=source, source_page=entry["page"], source_section=entry["section"], source_print=prints.get((source, entry["page"]), ""),
            status=entry["status"], published=True, position=number, reviewed_on=date.fromisoformat(content["reviewed_on"]) if entry["status"] == "verificada" else None, updated_at=now))
        count += 1
    return count
