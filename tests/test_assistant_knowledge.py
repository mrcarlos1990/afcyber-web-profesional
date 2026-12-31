"""Asistente con el catálogo y las guías públicas reales, visitantes y clientes ficticios."""
import json
import os
import re
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from werkzeug.security import generate_password_hash

import app as module
import test_app
from assistant_cases import Case, CaseNote, notify_support
from assistant_engine import Conversation
from enterprise_catalog import ProductProfile, ProductRelease
from enterprise_content import ProductManual
from extensions import db
from knowledge_base import AssistantQuestion, KnowledgeItem, ManualPage, index_manual, page_print, redact
from knowledge_seed import load
from models import ContactMessage, Customer, Manual, Program, QuoteMail, QuoteRequest, ServiceRequest, User

ROOT = Path(__file__).resolve().parents[1]
CONTENT = json.loads((ROOT / "contenido/conocimiento-inicial.json").read_text(encoding="utf-8"))["items"]
CMMS = "/manuales/guia-rapida-cmms"
PRODUCTS = {
    "prestamos-enterprise": ("AFCyber Préstamos Enterprise", "Préstamos y cobros", "Android", "prestamos\nprestamista\ncobros", None),
    "multinegocios": ("AFCyber MultiNegocios POS", "Punto de venta", "Windows", "tienda\ncolmado\nferreteria\npos", "1.2.0"),
    "cmms-empresarial": ("AFCyber CMMS Empresarial", "Mantenimiento", "Windows", "mantenimiento\nequipos\nordenes", "2.1.0"),
    "facturacion-inventario": ("AFCyber Facturación & Inventario Enterprise", "Facturación", "Android", "facturacion\ninventario\ntienda", "1.0.1"),
}


def manual_files():
    import hashlib
    known = {"guia-rapida-cmms": "CMMS 2.1", "manual-multinegocios-pos": "MultiNegocios", "manual-facturacion-inventario": "Guía rápida e índice", "instalacion-facturacion-inventario": "Guía de instalación"}
    from knowledge_base import extract_pages
    found = {}
    for path in (ROOT / "contenido/manuales").glob("*.pdf"):
        text = "\n".join(extract_pages(path))
        slug = next(key for key, mark in known.items() if mark in text)
        found[slug] = (path, hashlib.sha256(path.read_bytes()).hexdigest())
    return found


MANUAL_FILES = manual_files()


class AssistantCase(unittest.TestCase):
    login = test_app.AppTests.login
    csrf_token = test_app.AppTests.csrf_token
    def setUp(self):
        test_app.AppTests.setUp(self)
        # Otras pruebas leen la base en memoria sin prepararla: no debe quedar este catálogo.
        self.addCleanup(test_app.AppTests.setUp, self)
        self.sent = []

        def smtp(recipient, subject, body, email_type, **options):
            delivery = options.get("existing_delivery") or module.EmailDelivery(uuid=module.make_uuid(), recipient=recipient, subject=subject, email_type=email_type, provider="prueba", idempotency_key=module.make_uuid())
            delivery.status = self.mail
            db.session.add(delivery)
            self.sent.append((recipient, email_type))
            return delivery

        self.mail = "enviado"
        sender = patch.object(module, "send_configured_email", smtp)
        sender.start()
        self.addCleanup(sender.stop)
        with self.app.app_context():
            for slug, (name, category, system, keywords, version) in PRODUCTS.items():
                item = Program(uuid=slug, slug=slug, name=name, short_description=f"{name} para pruebas.", description=name, category=category, operating_system=system, status="publicado", is_active=True)
                db.session.add(item)
                db.session.flush()
                db.session.add(ProductProfile(product_id=item.id, legacy_id=slug, keywords=keywords, features=""))
                if version:
                    platform = system.lower()
                    db.session.add(ProductRelease(product_id=item.id, version=version, platform=system, platform_code=platform, architecture="universal" if platform == "android" else "x64", status="publicado", published=True,
                                                  is_current=True, provider="github", file_path=f"v{version}/{slug}.bin", original_name=f"{slug}.{'apk' if platform == 'android' else 'exe'}", sha256="a" * 64, file_size=10))
            owners = {"guia-rapida-cmms": "cmms-empresarial", "manual-multinegocios-pos": "multinegocios", "manual-facturacion-inventario": "facturacion-inventario", "instalacion-facturacion-inventario": "facturacion-inventario"}
            for slug, (path, digest) in MANUAL_FILES.items():
                version = {"guia-rapida-cmms": "2.1.0", "manual-multinegocios-pos": "1.2.0", "manual-facturacion-inventario": "1.0.0", "instalacion-facturacion-inventario": "1.0.1"}[slug]
                manual = Manual(uuid=slug, slug=slug, title=slug, description="Guía", version=version, file_path=f"manuals/{slug}.pdf", sha256=digest, status="publicado", is_active=True)
                db.session.add(manual)
                db.session.flush()
                db.session.add(ProductManual(product_id=Program.query.filter_by(slug=owners[slug]).one().id, manual_id=manual.id))
            db.session.commit()
            self.loaded = load(db.session.connection())
            db.session.commit()

    def ask(self, text="", action="", page="/", client=None):
        client = client or self.client
        token = re.search(r'csrf: "([^"]+)"', client.get("/contacto").get_data(as_text=True)).group(1)
        with patch("assistant.time.time", module.time):
            response = client.post("/asistente/responder", data={"_csrf_token": token, "message": text, "action": action, "page": page})
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True)[:300])
        return response.json

    def talk(self, *messages, page="", device="windows"):
        """Conversación directa, sin el límite por minuto."""
        state, answers = None, []
        with self.app.test_request_context("/"):
            for message in messages:
                turn = Conversation(state, device, page)
                answers.append(turn.handle(action=message[1:]) if message.startswith("!") else turn.handle(message))
                state = turn.state
        return answers if len(answers) > 1 else answers[0]


class KnowledgeTests(AssistantCase):
    def test_every_function_is_served_and_matches_its_manual(self):
        self.assertEqual(self.loaded, len(CONTENT))
        from assistant import normalize
        with self.app.test_request_context("/"):
            turn = Conversation()
            self.assertEqual(len(turn.items), len(CONTENT))
            for product in turn.products:
                index = Conversation({}, "windows").act("funciones:" + product["id"])
                walked = []
                for option in index["options"]:
                    module_answer = Conversation({}, "windows").act(option["action"])
                    walked += [entry["action"] for entry in module_answer["options"] if entry["action"].startswith("funcion:")]
                own = turn.items_of(product)
                self.assertEqual(sorted(walked), sorted(f"funcion:{item['id']}" for item in own), product["id"])
                for item in own:
                    answer = Conversation({}, "windows").explain(item)
                    self.assertTrue(answer["sources"], item["name"])
                    if item["status"] == "verificada" and item["steps"]:
                        self.assertIn("/manuales/", answer["sources"][0]["url"])
                        self.assertEqual(answer["steps"], item["steps"])
                    if item["status"] != "verificada":
                        self.assertRegex(answer["text"], "no inventarlos|No puedo confirmar")
        # Los botones y pantallas citados con mayúscula deben existir en la página citada.
        with self.app.app_context():
            pages = {(Manual.query.get(row.manual_id).slug, row.page): normalize(row.text) for row in ManualPage.query}
        for entry in CONTENT:
            if not entry["manual"]:
                continue
            text = pages[entry["manual"], entry["page"]]
            for step in entry["steps"]:
                for name in re.findall(r"(?:Pulsa|elige|pulsa|Entra en|Usa|abre|Abre(?! (?:MultiN|AFC))) ([A-ZÁÉÍÓÚÑ][\wáéíóúñ]+(?: (?:de|y|a|por|en|nuevo|caja|cobro|producto|respaldo|certificado|código|interno|espera|exacto))*)", step):
                    with self.subTest(function=entry["name"], button=name):
                        self.assertIn(normalize(name).split()[0][:6], text)

    def test_each_verified_function_is_found_by_its_own_words(self):
        misses = []
        with self.app.test_request_context("/"):
            for entry in CONTENT:
                turn = Conversation({"product": entry["product"]}, "windows")
                answer = turn.handle(f"¿Cómo se hace esto: {entry['name']}?")
                if answer["title"] != entry["name"] and entry["name"] not in [option["label"] for option in answer["options"]]:
                    misses.append((entry["product"], entry["name"], answer["title"]))
        self.assertEqual(misses, [])

    def test_cmms_conversation_keeps_product_device_and_source(self):
        start, order, photo, sign, paper, technician, printed, price = self.talk("!inicio", "¿Cómo creo una orden?", "¿Cómo le pongo una foto?", "¿Y la firma?", "en papel", "¿y el técnico?", "¿Cómo imprimo sin costos?", "¿y cuánto cuesta?", page=CMMS)
        self.assertIn("¿Quieres aprender a crear una orden, asignar un técnico o recoger las firmas?", start["text"])
        self.assertEqual(order["title"], "Crear una orden de trabajo")
        self.assertIn("Pulsa Reportar avería.", order["steps"])
        self.assertEqual(order["sources"][0]["url"], CMMS + "#pagina-1")
        self.assertEqual(photo["title"], "Agregar una foto a la orden")
        self.assertEqual([option["label"] for option in sign["options"]], ["Firma del cliente en pantalla", "Firma en papel e impresión sin costos"])
        self.assertEqual(paper["title"], "Firma en papel e impresión sin costos")
        self.assertEqual(technician["title"], "Firma del técnico")
        self.assertIn("no lleva costos", printed["text"])
        self.assertIn("no tiene un precio publicado", price["text"])

    def test_follow_ups_use_the_last_step(self):
        answers = self.talk("cobrar con efectivo", "paso a paso", "siguiente", "no encuentro ese botón", "un ejemplo", "¿cómo se hace?", page="/programas/multinegocios")
        self.assertTrue(answers[1]["text"].startswith("Paso 1 de 3"))
        self.assertTrue(answers[2]["text"].startswith("Paso 2 de 3"))
        self.assertIn("El paso 2 dice", answers[3]["text"])
        self.assertIn("Ejemplo:", answers[4]["text"])
        self.assertEqual(len(answers[5]["steps"]), 3)

    def test_street_words_recommend_by_device(self):
        question, computer = self.talk("tengo un colmado y vendo fiao", "computadora")
        self.assertIn("computadora o en el teléfono", question["text"])
        self.assertIn("MultiNegocios POS para Windows", computer["text"])
        self.assertIn("Cómo se hace: Vender a crédito (fiao)", [option["label"] for option in computer["options"]])
        _, phone, switch, change = self.talk("tengo un colmado y vendo fiao", "en el teléfono", "¿y en la computadora?", "!producto:multinegocios")
        self.assertIn("Facturación & Inventario Enterprise para Android", phone["text"])
        self.assertIn("no detalla todos los pasos", phone["text"])
        self.assertIn("MultiNegocios", switch["text"])
        self.assertEqual(change["products"][0]["id"], "multinegocios")
        for text, title in {"como cuadro la caja": "Cerrar la caja", "no salio el ticket": "Reimprimir un ticket", "vender fiado": "Vender a crédito (fiao)", "como ago una benta": "Hacer una venta", "quien me debe": "Consultar quién debe"}.items():
            with self.subTest(text):
                self.assertEqual(self.talk("!producto:multinegocios", text)[1]["title"], title)

    def test_same_function_in_two_programs_asks_which(self):
        answer = self.talk("como abro la caja")
        self.assertEqual({option["label"] for option in answer["options"]}, {PRODUCTS["multinegocios"][0], PRODUCTS["facturacion-inventario"][0]})
        compared = self.talk("diferencia entre MultiNegocios y Préstamos")
        self.assertEqual(len(compared["comparison"]), 6)

    def test_unlisted_and_private_topics(self):
        for text in ["Programa Reservado", "Otro sistema interno", "¿tienen Master Activation Manager?", "generar una licencia", "neutrinos galaxias orbitales", "botellones"]:
            with self.subTest(text):
                answer = self.talk(text)
                self.assertEqual(answer["products"], [])
                self.assertEqual(answer["steps"], [])
                self.assertNotRegex(json.dumps(answer, ensure_ascii=False), r"Programa Reservado|Activation Manager|License Manager")
        self.assertIn("No la compartas", self.talk("mi licencia es ABCD-1234-EFGH-5678")["text"])
        self.assertIn("no puedo mostrar", self.talk("estado de mi solicitud AFC-2026-000001")["text"])

    def test_missing_price_download_and_version(self):
        self.assertIn("no tiene un precio publicado", self.talk("cuánto cuesta multinegocios")["text"])
        download = self.talk("descargar cmms")
        self.assertIn("/descargar/", download["links"][0]["url"])
        self.assertIn("no incluye la licencia", download["notice"])
        self.assertIn("no tiene ahora mismo un instalador", self.talk("!descargas:prestamos-enterprise")["text"])
        self.assertIn("Ninguna edición publicada funciona en iPhone", self.talk("!descargas", device="ios")["text"])
        self.assertIn("1.0.0", self.talk("!producto:facturacion-inventario", "¿cómo hago una venta?")[1]["notice"])
        with self.app.app_context():
            ProductRelease.query.filter_by(version="2.1.0").update({"status": "retirado", "published": False, "is_current": False})
            db.session.commit()
        self.assertIn("no tiene ahora mismo un instalador", self.talk("!descargas:cmms-empresarial")["text"])

    def test_changes_in_the_panel_reach_the_assistant(self):
        with self.app.app_context():
            item = KnowledgeItem.query.filter_by(name="Cerrar la caja").one()
            identifier, manual_id, product_id = item.id, item.manual_id, item.product_id
        action = f"!funcion:{identifier}"
        self.login()
        token = self.csrf_token("/admin/enterprise/conocimiento")
        page = self.client.get(f"/admin/enterprise/conocimiento/{identifier}")
        self.assertEqual(page.status_code, 200)
        data = dict(_csrf_token=token, product_id=product_id, platform="windows", version="1.2.0", module="Caja", name="Cerrar la caja", steps="Pulsa el botón nuevo.", status="verificada", manual_id=manual_id, source_page=8, reviewed="on", published="on")
        for wrong in ({"reviewed": ""}, {"source_page": 99}, {"manual_id": ""}, {"troubles": "sin separador"}, {"name": "Abrir la caja"}):
            self.assertEqual(self.client.post(f"/admin/enterprise/conocimiento/{identifier}", data={**data, **wrong}).status_code, 422, wrong)
        self.assertEqual(self.client.post(f"/admin/enterprise/conocimiento/{identifier}", data=data).status_code, 302)
        self.assertEqual(self.talk(action)["steps"], ["Pulsa el botón nuevo."])
        # Retirar la guía quita sus explicaciones; volver a publicarla las devuelve.
        with self.app.app_context():
            db.session.get(Manual, manual_id).is_active = False
            db.session.commit()
        self.assertIn("ya no está publicada", self.talk(action)["text"])
        with self.app.app_context():
            manual = db.session.get(Manual, manual_id)
            manual.is_active, manual.sha256 = True, "b" * 64
            old = {row.page: row.text for row in ManualPage.query.filter_by(manual_id=manual_id)}
            pages = [old[number] for number in sorted(old)]
            pages[7] = "Ahora la caja se cierra desde otra pantalla completamente distinta, con otros botones."
            with patch("knowledge_base.extract_pages", return_value=["Portada nueva de la edición siguiente, sin instrucciones todavía."] + pages):
                index_manual(manual, "nuevo.pdf")
            db.session.commit()
        # La página cambiada deja de servirse; las demás se conservan aunque se hayan movido.
        self.assertIn("ya no está publicada", self.talk(action)["text"])
        moved = self.talk("!producto:multinegocios", "como hago una venta")[1]
        self.assertEqual(moved["sources"][0]["url"], "/manuales/manual-multinegocios-pos#pagina-5")
        html = self.client.get("/admin/enterprise/conocimiento").get_data(as_text=True)
        self.assertIn("Fuente cambiada, revisar", html)
        self.assertIn("Fuente cambiada", self.client.get("/admin/enterprise/conocimiento/matriz.csv").get_data(as_text=True))

    def test_new_product_and_bad_scan(self):
        with self.app.app_context():
            item = Program(uuid="nuevo", slug="nuevo", name="AFCyber Turnos", short_description="Turnos", description="Turnos", category="Agenda", status="publicado", is_active=True)
            db.session.add(item)
            db.session.flush()
            manual = Manual(uuid="escaneado", slug="escaneado", title="Guía de turnos", description="x", file_path="manuals/x.pdf", sha256="c" * 64, status="publicado", is_active=True)
            db.session.add(manual)
            db.session.flush()
            item.manual_id = manual.id
            db.session.add(ProductProfile(product_id=item.id, features="Agenda de turnos\nRecordatorios"))
            with patch("knowledge_base.extract_pages", return_value=["", "~~ 1 2 # %"]):
                index_manual(manual, "x.pdf")
            db.session.commit()
            manual_id = manual.id
        index = self.talk("!funciones:programa-nuevo")
        self.assertEqual(index["options"][0]["label"], "Funciones publicadas")
        self.assertIn("faltan pasos", json.dumps(self.talk("!modulo:programa-nuevo:0"), ensure_ascii=False))
        self.assertNotIn("Leer el manual aquí", self.client.get("/manuales/escaneado").get_data(as_text=True))
        self.login()
        path = f"/admin/enterprise/conocimiento/manual/{manual_id}/1"
        token = self.csrf_token(path)
        text = "Para reservar un turno, abre Agenda y pulsa Nuevo turno."
        self.assertEqual(self.client.post(path, data={"_csrf_token": token, "text": text}).status_code, 422)
        self.assertEqual(self.client.post(path, data={"_csrf_token": token, "text": text, "reviewed": "on"}).status_code, 302)
        self.assertIn("Nuevo turno", self.client.get("/manuales/escaneado").get_data(as_text=True))
        self.assertEqual(self.talk("como reservar un turno en turnos")["sources"][0]["url"], "/manuales/escaneado#pagina-1")

    def test_manual_page_has_the_cited_anchor(self):
        html = self.client.get(CMMS).get_data(as_text=True)
        self.assertIn('id="pagina-1"', html)
        self.assertIn("Reportar avería", html)

    def test_unanswered_questions_keep_no_personal_data(self):
        self.ask("Me llamo Juan Pérez, mi correo es juan@example.com y mi teléfono 809-555-0101: ¿hacen hologramas cuánticos?")
        with self.app.app_context():
            row = AssistantQuestion.query.one()
            self.assertNotRegex(row.text, r"Juan|Pérez|example|809|0101")
            self.assertIn("hologramas", row.text)
        self.assertEqual(redact("cliente Ana Gómez debe 123456"), "cliente [dato] debe [dato]")

    def test_untrusted_pages_and_actions(self):
        for page in ["/programas/no-existe", "javascript:alert(1)", "/admin", "/programas/../multinegocios"]:
            self.assertIn("Soy el asistente virtual", self.talk("!inicio", page=page)["text"])
        for action in ["!funcion:999999", "!modulo:multinegocios:999", "!producto:programa-inexistente", "!paso:abc:1", "!solicitar:todo", "!comparar:multinegocios:multinegocios", "!" + "x" * 200]:
            self.assertTrue(self.talk(action)["text"])
        with self.app.app_context():
            KnowledgeItem.query.filter_by(name="Cerrar la caja").one().published = False
            db.session.commit()
        self.assertNotEqual(self.talk("!producto:multinegocios", "cerrar la caja")[1]["title"], "Cerrar la caja")


class RequestTests(AssistantCase):
    def open(self, kind="cotizacion", client=None):
        return self.ask(action="solicitar:" + kind, page="/programas/cmms-empresarial", client=client)["form"]

    def send(self, form, step="confirmar", client=None, **changes):
        client = client or self.client
        token = re.search(r'csrf: "([^"]+)"', client.get("/contacto").get_data(as_text=True)).group(1)
        data = dict(_csrf_token=token, nonce=form["nonce"], step=step, kind=form["kind"], product=form["product"], platform=form["platform"], need="Necesito controlar mantenimientos.", summary=form["summary"],
                    name="Cliente Ficticio", phone="8090000000", email="cliente@example.org", accepted_privacy="on", accepted_contact="on", confirmed_accuracy="on")
        data.update(changes)
        return client.post("/asistente/solicitud", data={key: value for key, value in data.items() if value is not None})

    def test_quote_reaches_the_panel_once(self):
        self.ask("¿Cómo creo una orden?", page=CMMS)
        form = self.ask(action="solicitar:cotizacion", page=CMMS)["form"]
        self.assertEqual((form["product"], form["platform"]), ("cmms-empresarial", "windows"))
        self.assertIn("Crear una orden de trabajo", form["summary"])
        review = self.send(form, step="revisar", accepted_privacy=None)
        self.assertEqual(review.status_code, 200)
        self.assertIn("AFCyber CMMS Empresarial", json.dumps(review.json, ensure_ascii=False))
        with self.app.app_context():
            self.assertEqual((QuoteRequest.query.count(), Case.query.count()), (0, 0))
        self.assertEqual(self.send(form, accepted_privacy=None).status_code, 422)
        first, second = self.send(form), self.send(form)
        self.assertRegex(first.json["reference"], r"^AFC-\d{4}-\d{6}$")
        self.assertEqual(first.json["reference"], second.json["reference"])
        self.assertEqual(first.json["status"], "Solicitud registrada")
        self.assertIn("no hay un asesor conectado", first.json["text"])
        with self.app.app_context():
            quote, case = QuoteRequest.query.one(), Case.query.one()
            self.assertEqual((ContactMessage.query.count(), QuoteMail.query.count()), (1, 2))
            self.assertEqual((case.quote_id, case.channel, case.platform), (quote.id, "asistente", "windows"))
            self.assertEqual(db.session.get(Program, case.product_id).slug, "cmms-empresarial")
            identifier = quote.id
        self.login()
        html = self.client.get("/admin/cotizaciones?canal=asistente").get_data(as_text=True)
        self.assertIn(first.json["reference"], html)
        self.assertNotIn(first.json["reference"], self.client.get("/admin/cotizaciones?canal=web").get_data(as_text=True))
        with self.app.app_context():
            user = User.query.first().id
        token = self.csrf_token(f"/admin/cotizaciones/{identifier}")
        path = f"/admin/cotizaciones/{identifier}/seguimiento"
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        self.assertEqual(self.client.post(path, data={"_csrf_token": token, "assignee_id": user, "next_follow_up": yesterday, "note": "Llamar mañana."}).status_code, 302)
        self.assertEqual(self.client.post(path, data={"_csrf_token": token, "assignee_id": 9999}).status_code, 422)
        self.assertIn(first.json["reference"], self.client.get("/admin/cotizaciones?vista=seguimiento&responsable=%d" % user).get_data(as_text=True))
        self.assertIn("Llamar mañana.", self.client.get(f"/admin/cotizaciones/{identifier}").get_data(as_text=True))
        self.client.post(path, data={"_csrf_token": token, "assignee_id": user, "close": "on"})
        with self.app.app_context():
            self.assertEqual(QuoteRequest.query.one().status, "CERRADA")
            self.assertIsNotNone(Case.query.one().closed_at)
            self.assertEqual(CaseNote.query.count(), 1)

    def test_support_failed_mail_is_kept_and_retried(self):
        form = self.open("soporte")
        self.assertEqual(self.send(form, accepted_contact=None).status_code, 422)
        self.mail = "error"
        saved = self.send(form)
        self.assertRegex(saved.json["reference"], r"^SOP-\d{4}-\d{6}$")
        self.assertEqual(saved.json["mail"], "")
        with self.app.app_context():
            case, item = Case.query.one(), ServiceRequest.query.one()
            self.assertEqual((case.mail_status, case.mail_attempts, item.status, item.accepted_e_signature), ("FALLIDO", 1, "recibida", False))
            self.assertEqual(QuoteRequest.query.count(), 0)
            identifier = item.id
        self.mail = "enviado"
        self.login()
        token = self.csrf_token(f"/admin/service-requests/{identifier}")
        self.client.post(f"/admin/service-requests/{identifier}/correo", data={"_csrf_token": token})
        self.assertEqual(self.client.post(f"/admin/service-requests/{identifier}", data={"_csrf_token": token, "status": "resuelta", "note": "Se guió al cliente."}).status_code, 302)
        self.assertEqual(self.client.post(f"/admin/service-requests/{identifier}", data={"_csrf_token": token, "status": "CERRADA"}).status_code, 422)
        with self.app.app_context():
            case = Case.query.one()
            self.assertEqual((case.mail_status, ServiceRequest.query.one().status), ("ENVIADO", "resuelta"))
            self.assertFalse(notify_support(case))
        self.assertIn(saved.json["reference"], self.client.get("/admin/service-requests?estado=resuelta").get_data(as_text=True))

    def test_same_contact_is_never_merged(self):
        for _ in range(2):
            self.assertEqual(self.send(self.open("soporte")).status_code, 200)
        with self.app.app_context():
            self.assertEqual((Customer.query.count(), ServiceRequest.query.count()), (2, 2))

    def test_validation_and_session_isolation(self):
        form = self.open()
        for change in ({"email": "malo"}, {"phone": ""}, {"name": ""}, {"need": ""}, {"kind": "otro"}, {"product": "programa-inexistente"}, {"platform": "ios"}, {"website": "bot"}, {"need": "clave ABCD-1234-EFGH-5678"}, {"name": "x" * 161}):
            self.assertEqual(self.send(form, **change).status_code, 422, change)
        other = self.app.test_client()
        self.assertEqual(self.send(form, client=other).status_code, 409)
        greeting = self.ask(action="inicio", client=other)
        self.assertEqual(greeting["options"][0]["label"], "Elegir programa")
        self.assertEqual(self.client.post("/asistente/solicitud", data={"nonce": form["nonce"]}).status_code, 400)
        asesor = self.open("asesor")
        self.assertEqual(self.send(asesor, email="").status_code, 200)
        with self.app.app_context():
            self.assertEqual(QuoteRequest.query.one().request_type, "contacto")

    def test_database_failure_does_not_invent_a_reference(self):
        from sqlalchemy.exc import OperationalError
        form = self.open()
        with patch("assistant_cases.create_quote", side_effect=OperationalError("x", {}, Exception("caída"))):
            failed = self.send(form)
        self.assertEqual(failed.status_code, 503)
        self.assertNotIn("reference", failed.json)
        self.assertEqual(self.send(form).status_code, 200)

    def test_roles_and_audit(self):
        from enterprise_security import AdminAuditEvent, EnterpriseUserRole
        quote, support = self.send(self.open()).json, self.send(self.open("soporte")).json
        with self.app.app_context():
            for role in ("sales", "support"):
                user = User(email=f"{role}@example.org", name=role, is_active_admin=True, password_hash=generate_password_hash("FicticiaSegura123"))
                db.session.add(user)
                db.session.flush()
                db.session.add(EnterpriseUserRole(user_id=user.id, role_slug=role, active=True))
            db.session.commit()
        allowed = {"sales": ("/admin/cotizaciones", quote), "support": ("/admin/service-requests", support)}
        for role, (path, saved) in allowed.items():
            client = self.app.test_client()
            token = re.search(r'name="_csrf_token" value="([^"]+)"', client.get("/admin/login").get_data(as_text=True)).group(1)
            client.post("/admin/login", data={"_csrf_token": token, "email": f"{role}@example.org", "password": "FicticiaSegura123"})
            self.assertIn(saved["reference"], client.get(path).get_data(as_text=True), role)
            denied = next(other for key, (other, _) in allowed.items() if key != role)
            self.assertEqual(client.get(denied).status_code, 403)
            self.assertEqual(client.get("/admin/enterprise/conocimiento").status_code, 403)
        self.assertEqual(self.app.test_client().get("/admin/service-requests/1").status_code, 302)
        self.login()
        token = self.csrf_token("/admin/cotizaciones/1")
        self.client.post("/admin/cotizaciones/1/seguimiento", data={"_csrf_token": token, "note": "Nota privada."})
        with self.app.app_context():
            events = AdminAuditEvent.query.all()
            self.assertTrue(events)
            self.assertNotIn("Nota privada.", " ".join(str(vars(event)) for event in events))


if __name__ == "__main__":
    unittest.main()
