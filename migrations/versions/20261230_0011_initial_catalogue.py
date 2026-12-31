"""Catálogo, manuales, capturas y versiones finales aprobadas para la publicación inicial.

Solo añade lo que falta: nunca modifica un producto, manual o versión que ya exista.
"""
import hashlib
import json
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

from alembic import op
import sqlalchemy as sa
from PIL import Image

revision = "20261230_0011"
down_revision = "20261230_0010"
branch_labels = None
depends_on = None

ROOT = Path(__file__).resolve().parents[2]


def upgrade():
    bind = op.get_bind()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    content = json.loads((ROOT / "contenido/catalogo-inicial.json").read_text(encoding="utf-8"))
    meta = sa.MetaData()
    table = lambda name: sa.Table(name, meta, autoload_with=bind)
    program, manual, profile = table("program"), table("manual"), table("enterprise_product_profile")
    image, release, stored = table("enterprise_product_image"), table("enterprise_product_release"), table("enterprise_stored_file")
    link, user = table("enterprise_product_manual"), table("user")
    owner = bind.execute(sa.select(user.c.id).order_by(user.c.id).limit(1)).scalar()

    manuals = {}
    for item in content["manuals"]:
        found = bind.execute(sa.select(manual.c.id).where(manual.c.slug == item["slug"])).scalar()
        if found is None:
            data = (ROOT / "contenido/manuales" / item["file"]).read_bytes()
            digest, key = hashlib.sha256(data).hexdigest(), "manuals/" + item["file"]
            if bind.execute(sa.select(stored.c.key).where(stored.c.key == key)).scalar() is None:
                bind.execute(stored.insert().values(key=key, data=data, sha256=digest, byte_size=len(data), created_at=now))
            found = bind.execute(manual.insert().values(uuid=str(uuid.uuid4()), slug=item["slug"], title=item["title"], related_item=item["related_item"], category=item["category"],
                version=item["version"], description=item["description"], file_format="PDF", file_size=len(data), file_path=key, sha256=digest, updated_on=date.fromisoformat(item["updated_on"]),
                download_count=0, status="publicado", is_active=True, created_at=now, updated_at=now)).inserted_primary_key[0]
        manuals[item["slug"]] = found

    for item in content["products"]:
        if bind.execute(sa.select(program.c.id).where(sa.or_(program.c.slug == item["slug"], program.c.name == item["name"]))).scalar() is not None:
            continue
        if bind.execute(sa.select(profile.c.product_id).where(profile.c.legacy_id == item["slug"])).scalar() is not None:
            continue
        product = bind.execute(program.insert().values(uuid=str(uuid.uuid4()), slug=item["slug"], name=item["name"], version=item["releases"][0]["version"] if item["releases"] else "",
            short_description=item["short_description"], description=item["description"], category=item["category"], target_business=item["target_business"], operating_system=item["operating_system"],
            architecture=item["architecture"], file_size=0, license_type=item["license_type"], requirements=item["requirements"], manual_id=manuals[item["manuals"][0]] if item["manuals"] else None,
            status="publicado", is_active=True, is_featured=item["featured"], download_count=0, created_at=now, updated_at=now)).inserted_primary_key[0]
        bind.execute(profile.insert().values(product_id=product, legacy_id=item["slug"], commercial_status=item["status"], features="\n".join(item["features"]), benefits="",
            keywords="\n".join(item["keywords"]), faqs=json.dumps(item["faqs"], ensure_ascii=False), demo_available=True, is_internal=False))
        for slug in item["manuals"]:
            bind.execute(link.insert().values(product_id=product, manual_id=manuals[slug], created_at=now))
        for position, (name, title, alt) in enumerate(item["images"] if owner else []):
            path = ROOT / "static/images/productos" / name
            data = path.read_bytes()
            with Image.open(path) as picture:
                width, height = picture.size
            bind.execute(image.insert().values(id=uuid.uuid4().hex, product_id=product, provider="static", bucket="static", object_key=name, sha256=hashlib.sha256(data).hexdigest(),
                byte_size=len(data), width=width, height=height, title=title, description="", alt=alt, position=position, visible=True, is_cover=position == 0, uploaded_by=owner, created_at=now))
        for entry in item["releases"]:
            android = entry["platform_code"] == "android"
            bind.execute(release.insert().values(product_id=product, version=entry["version"], platform=entry["platform"], platform_code=entry["platform_code"], architecture=entry["architecture"],
                release_notes=entry["notes"], published_on=date.fromisoformat(entry["published_on"]), published=True, status="publicado", is_current=True, provider="github",
                file_path=entry["tag"] + "/" + entry["file"], original_name=entry["file"], sha256=entry["sha256"], file_size=entry["size"], min_os=entry["min_os"] or None,
                mime_type="application/vnd.android.package-archive" if android else "application/vnd.microsoft.portable-executable", package_id=entry.get("package_id"), version_code=entry.get("version_code"),
                signature_status=entry["signature_status"], signature_detail="Firma de Android comprobada" if android else "Sin firma digital de código", signer_sha256=entry.get("signer_sha256"),
                warnings="[]" if android else json.dumps(["El instalador no tiene firma digital de código. La web lo indicará."], ensure_ascii=False), uploaded_by=owner, published_by=owner, published_at=now, created_at=now))


def downgrade():
    raise RuntimeError("El contenido publicado se conserva. Retírelo desde el panel si ya no corresponde.")
