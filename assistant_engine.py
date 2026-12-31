"""Conversación del asistente: reglas y búsqueda local en español, sin servicios externos.

Recibe un texto o una acción y un estado pequeño (producto, plataforma, función, paso) que vive en la
sesión del visitante y no contiene datos personales.
"""
import re
from difflib import SequenceMatcher, get_close_matches
from functools import lru_cache
from math import log

from knowledge_base import PLATFORMS, manual_passages, public_items

GREETING = "¡Hola! Soy el asistente virtual de AFCyber. ¿Quieres elegir un programa, aprender a usarlo o resolver un problema?"
START_OPTIONS = [("Elegir programa", "elegir"), ("Ver funciones", "funciones"), ("Descargas", "descargas"), ("Cotizar", "solicitar:cotizacion"), ("Soporte", "solicitar:soporte")]
# Preguntas de entrada por producto; los demás usan sus primeras funciones con pasos.
STARTERS = {
    "cmms-empresarial": ("¿Quieres aprender a crear una orden, asignar un técnico o recoger las firmas?",
                         ["Crear una orden de trabajo", "Asignar un técnico", "Firma del cliente en pantalla"]),
    "multinegocios": ("¿Quieres aprender a hacer una venta, vender fiao o cuadrar la caja?",
                      ["Hacer una venta", "Vender a crédito (fiao)", "Cerrar la caja"]),
    "facturacion-inventario": ("¿Quieres instalar la aplicación, preparar el negocio o hacer tu primera venta?",
                               ["Instalar la aplicación", "Preparar el negocio", "Hacer una venta"]),
}
REQUESTS = {"cotizacion": "Cotizar", "licencia": "Solicitar licencia", "soporte": "Pedir soporte", "asesor": "Hablar con un asesor"}

STOP = set("""a al ante aqui ahi ahora algo alguien algun alguna asi aun ayer hoy bien buen buena bueno cada como con cual cuales cuando cuanto de del desde donde e el ella ellos en entonces era es esa ese eso
esta estan estar este esto estoy favor fue ha hace hacer hacerlo hago ago haria hay hola gracias la las le les lo los mas me mi mis mucho muy necesito no nos o oye para pero por porque puede pueden puedo pues que
quien quiero quisiera saber se sea ser si sin sobre solo son su sus tal tambien te tengo tiene tienen tu tus un una uno unos unas usar uso usted ver vez voy y ya yo explica explicame explicar dime decirme
ensename enseñame ensenar aprender ayuda ayudame ayudar programa programas sistema software app aplicacion afcyber producto productos necesita debo deberia manera forma parte paso pasos funciona funcion
cosa cosas mostrar muestrame muestra info informacion conocer realizar poder vamos va ir mismo misma""".split())
IRREGULAR = {"cierr": "cerr", "pong": "pon", "pues": "pon", "devuelv": "devolv", "devolu": "devolv", "devoluc": "devolv", "pruebo": "prob", "imprim": "impr", "impres": "impr", "impresi": "impr",
             "impresor": "impresor", "reimprim": "reimpr", "reimpres": "reimpr", "vend": "vent", "fiad": "fi", "fia": "fi", "fio": "fi", "tick": "ticket", "telefon": "celular", "movil": "celular",
             "tablet": "celular", "tablets": "celular", "compu": "comput", "pc": "comput", "laptop": "comput", "computador": "comput", "ordenador": "comput", "averi": "averi", "clav": "contrasen",
             "backup": "respald", "factur": "factur", "recib": "recib", "wasap": "whatsapp", "guasap": "whatsapp", "muestr": "mostr", "renuev": "renov", "cuadr": "cuadr", "hagan": "hac"}
ANDROID = {"celular", "celulares", "telefono", "telefonos", "movil", "tableta", "tablet", "tablets", "android", "cel"}
WINDOWS = {"computadora", "computadoras", "computador", "compu", "pc", "laptop", "windows", "ordenador", "escritorio"}
IOS = {"iphone", "ipad", "ios", "mac", "macbook"}
# Palabras de la calle que apuntan a una necesidad publicada.
NEEDS = {"colmado": "tienda venta", "colmadon": "tienda venta", "bodega": "tienda venta", "minimarket": "tienda venta", "supermercado": "tienda venta", "farmacia": "tienda venta", "boutique": "tienda venta",
         "ferreteria": "ferreteria tienda venta", "tienda": "tienda venta", "cafeteria": "tienda venta", "prestamista": "prestamo", "presto": "prestamo", "prestar": "prestamo", "financiera": "prestamo",
         "cuota": "prestamo", "cuotas": "prestamo", "mora": "prestamo", "taller": "mantenimiento", "maquinas": "mantenimiento equipo", "maquina": "mantenimiento equipo", "averias": "mantenimiento",
         "averia": "mantenimiento", "tecnicos": "mantenimiento", "fiao": "credito", "fiado": "credito", "fiar": "credito"}
# Necesidades frecuentes sin programa publicado. Solo se usan si ningún producto público encaja.
UNLISTED = {"botellon": "la venta y el reparto de botellones de agua", "botellones": "la venta y el reparto de botellones de agua"}
SECRET = re.compile(r"\b(secretos?|credenciales|administrativas?|generador(es)?|keygen|crack\w*|piratear|pirata|master activation|license manager|base de datos de clientes)\b|generar (una |la |mi )?licencias?")
KEY = re.compile(r"\b[A-Z0-9]{4,8}(?:-[A-Z0-9]{4,8}){2,}\b")
COMPARE = re.compile(r"\bcompar(ar|a|ame|arlos|acion)\b|\bdiferencias?\b|\bversus\b|\bvs\b")
HOWTO = re.compile(r"\b(como|pasos?|de que forma|que hago para|ensename|explicame|donde (?:esta|registro|creo|veo|pongo|encuentro|se))\b")


@lru_cache(maxsize=20000)
def stem(word):
    word = re.sub(r"(?<=[aei]r)(lo|la|le|los|las|les|me|se|nos|selo|sela)$", "", word)
    if len(word) > 4:
        for suffix in ("aciones", "uciones", "iciones", "acion", "ucion", "icion", "iendo", "ando", "ados", "adas", "ado", "ada", "ar", "er", "ir", "es", "os", "as", "o", "a", "e", "s"):
            if word.endswith(suffix) and len(word) - len(suffix) >= 3:
                word = word[:-len(suffix)]
                break
    elif len(word) == 4 and word[-1] in "aoes":
        word = word[:-1]
    # Se escribe como suena: «benta», «ora», «taza» por «tasa».
    return IRREGULAR.get(word, word).removeprefix("h").replace("v", "b").replace("z", "s").replace("ll", "y")


@lru_cache(maxsize=4096)
def stems(text):
    from assistant import normalize
    return tuple(dict.fromkeys(stem(word) for word in normalize(text).split() if word not in STOP and (len(word) > 1 or word.isdigit())))


def phrases(item):
    """Formas de nombrar la función, con su peso."""
    yield item["name"], 1.0
    for value in item["synonyms"]:
        yield value, 1.0
    for problem, _ in item["troubles"]:
        yield problem, 0.92


class Search:
    def __init__(self, items):
        self.items = items
        self.seen = {}
        for item in items:
            words = {word for text, _ in phrases(item) for word in stems(text)}
            for word in words:
                self.seen[word] = self.seen.get(word, 0) + 1
        self.total = max(1, len(items))

    def weight(self, word):
        return log(1 + self.total / self.seen.get(word, 1)) if word in self.seen else 2.0

    def repair(self, words):
        """Corrige errores de tecleo con el vocabulario de las propias fichas."""
        result = []
        for word in words:
            if word not in self.seen and len(word) >= 4:
                close = get_close_matches(word, self.seen, 1, 0.8)
                word = close[0] if close else word
            result.append(word)
        return tuple(dict.fromkeys(result))

    def rank(self, words, module=None, platform="", nearby=0.1):
        words = self.repair(words)
        asked = sum(self.weight(word) for word in words)
        if not asked:
            return []
        result = []
        for item in self.items:
            best = 0
            for text, value in phrases(item):
                own = stems(text)
                common = [word for word in words if word in own]
                if not common:
                    continue
                hit = sum(self.weight(word) for word in common)
                recall = hit / asked
                if recall < 0.3:
                    continue
                best = max(best, value * (0.6 * hit / sum(self.weight(word) for word in own) + 0.4 * recall))
            if best:
                best += (nearby if module and item["module"] == module else 0) + (0.04 if platform and item["platform"] in ("", platform) else 0)
                result.append((best, item))
        return sorted(result, key=lambda pair: (-pair[0], pair[1]["position"]))


def says(query, words):
    return bool(set(query.split()) & words)


def platform_in(query):
    return "ios" if says(query, IOS) else "android" if says(query, ANDROID) else "windows" if says(query, WINDOWS) else ""


class Conversation:
    """Un turno. handle() devuelve la respuesta; self.state queda listo para guardarse."""

    def __init__(self, state=None, device="otro", page=""):
        from assistant import FALLBACK
        from enterprise_downloads import catalogue
        self.fallback = FALLBACK
        self.state = dict(state or {})
        self.products = catalogue(device)
        self.by_id = {product["id"]: product for product in self.products}
        self.by_program = {product["program_id"]: product for product in self.products if product.get("program_id")}
        self.device = device
        self.unanswered = False
        self._items = None
        if self.state.get("product") and self.state["product"] not in self.by_id:
            self.drop_product()
        self.open_page(page)

    # --- Datos ---------------------------------------------------------------
    @property
    def items(self):
        if self._items is None:
            self._items = public_items(self.products)
        return self._items

    @property
    def product(self):
        return self.by_id.get(self.state.get("product"))

    def items_of(self, product):
        return [item for item in self.items if item["product_id"] == product.get("program_id")] if product else []

    def item(self, identifier):
        return next((item for item in self.items if str(item["id"]) == str(identifier)), None)

    def modules(self, product):
        return list(dict.fromkeys(item["module"] for item in self.items_of(product)))

    def drop_product(self):
        for key in ("product", "item", "module", "step", "version", "options"):
            self.state.pop(key, None)

    def set_product(self, product):
        if self.state.get("product") != product["id"]:
            self.drop_product()
            self.state["product"] = product["id"]
        self.state.pop("need", None)

    def open_page(self, page):
        """La página abierta fija el producto solo si su dirección corresponde a algo público."""
        match = re.fullmatch(r"/(programas|suite|productos|manuales)/([a-z0-9-]{1,180})/?", page or "")
        found = None
        if match:
            kind, slug = match.groups()
            for product in self.products:
                own = [product["id"], product["url"].rstrip("/").rsplit("/", 1)[-1]] if kind != "manuales" else [manual["url"].rsplit("/", 1)[-1] for manual in product.get("manuals", [])]
                if slug in own:
                    found = product
                    break
        self.page_product = found
        key = found["id"] if found else ""
        if found and self.state.get("page") != key:
            self.set_product(found)
        self.state["page"] = key

    # --- Respuestas ----------------------------------------------------------
    def answer(self, text, options=(), here="", **extra):
        options = [(label, action) for label, action in options if label and action][:9]
        self.state["options"] = [[label[:60], action] for label, action in options]
        result = dict(text=text, title="", products=[], services=[], categories=[], comparison=[], links=[], sources=[], steps=[], details=[], notice="",
                      options=[{"label": label, "action": action} for label, action in options], here=here)
        result.update(extra)
        return result

    def request_options(self):
        return [(REQUESTS[kind], "solicitar:" + kind) for kind in ("cotizacion", "soporte", "asesor")]

    def unknown(self, message="", text=""):
        self.unanswered = True
        options = [("Ver funciones", "funciones")] if self.product else [("Elegir programa", "elegir")]
        return self.answer(text or self.fallback, options + self.request_options(), links=[dict(label="Contacto", url="/contacto")])

    def welcome(self):
        product = self.product
        if not product:
            return self.answer(GREETING, START_OPTIONS, here="inicio")
        current = self.item(self.state.get("item"))
        if current and not (self.page_product and self.page_product["id"] != product["id"]):
            return self.answer(f"¡Hola de nuevo! Estábamos con {product['name']}: «{current['name']}». ¿Seguimos?",
                               [("Seguir", f"funcion:{current['id']}"), ("Ver funciones", "funciones:" + product["id"]), ("Elegir otro programa", "elegir"), ("Empezar de nuevo", "reiniciar")], here="inicio")
        question, featured = self.starter(product)
        return self.answer(f"¡Hola! Estás viendo {product['name']}. {question}", featured + self.product_actions(product), here="inicio")

    def starter(self, product):
        own = self.items_of(product)
        question, names = STARTERS.get(product["id"], ("", []))
        chosen = [item for name in names for item in own if item["name"] == name]
        if len(chosen) != len(names) or not chosen:
            chosen = ([item for item in own if item["status"] == "verificada" and item["steps"]] or own)[:3]
            question = "¿Qué quieres hacer?"
        return question, [(item["name"], f"funcion:{item['id']}") for item in chosen]

    def product_actions(self, product):
        return [("Ver todas las funciones", "funciones:" + product["id"]), ("Descargar", "descargas:" + product["id"]), ("Cotizar", "solicitar:cotizacion"), ("Pedir soporte", "solicitar:soporte")]

    def choose(self, text="¿Qué programa te interesa?"):
        return self.answer(text, [(product["name"], "producto:" + product["id"]) for product in self.products], here="elegir",
                           categories=sorted({product["category"] for product in self.products}), products=self.products)

    def about(self, product):
        self.set_product(product)
        for key in ("item", "module", "step"):
            self.state.pop(key, None)
        _, featured = self.starter(product)
        platforms = ", ".join(PLATFORMS.get(value, value) for value in product["platforms"]) or product.get("platform") or "sin plataforma publicada"
        text = f"{product['description']}\nPlataforma: {platforms}."
        return self.answer(text, featured + self.product_actions(product), here="producto:" + product["id"], title=product["name"], products=[product],
                           links=[dict(label="Ver la página del programa", url=product["url"])], sources=[dict(label="Ficha pública de " + product["name"], url=product["url"])])

    def index(self, product):
        self.set_product(product)
        own, modules = self.items_of(product), self.modules(product)
        if not own:
            return self.answer(f"{product['name']} todavía no tiene funciones publicadas en detalle. Puedo pasarte con un asesor.", self.request_options(), here="funciones:" + product["id"], products=[product])
        ready = sum(item["status"] == "verificada" for item in own)
        text = f"Tengo {len(own)} funciones en {len(modules)} módulos; {ready} con explicación verificada. Elige un módulo o escribe lo que quieres hacer."
        if not ready:
            text = f"Conozco {len(own)} funciones por su ficha pública, pero este programa no tiene una guía publicada con los pasos. Elige un módulo."
        return self.answer(text, [(module, f"modulo:{product['id']}:{number}") for number, module in enumerate(modules)], here="funciones:" + product["id"], title="Funciones de " + product["name"])

    def module(self, product, number):
        modules = self.modules(product)
        if not 0 <= number < len(modules):
            return self.index(product)
        self.set_product(product)
        self.state["module"] = modules[number]
        own = [item for item in self.items_of(product) if item["module"] == modules[number]]
        mark = {"verificada": "", "faltan_pasos": " · faltan pasos", "pendiente": " · por confirmar"}
        result = self.answer("Elige una función para ver la explicación.", [(item["name"] + mark[item["status"]], f"funcion:{item['id']}") for item in own][:8] + [("Volver al índice", "funciones:" + product["id"])],
                             here=f"modulo:{product['id']}:{number}", title=f"{modules[number]} · {product['name']}")
        if len(own) > 8:
            result["options"] = [{"label": item["name"] + mark[item["status"]], "action": f"funcion:{item['id']}"} for item in own] + [{"label": "Volver al índice", "action": "funciones:" + product["id"]}]
        return result

    def version_notice(self, product, item):
        source = (item["source"] or {}).get("version") or item["version"]
        mine = self.state.get("version")
        if mine and source and mine != source:
            return f"Esta explicación corresponde a la versión {source} y tú indicaste la {mine}. Algún botón puede estar en otro lugar."
        current = next((entry["version"] for entry in product.get("editions", []) if entry["platform"] == item["platform"]), "")
        if source and current and source != current and item["version"] != current:
            return f"La guía es de la versión {source} y la publicada es la {current}. Algún botón puede estar en otro lugar."
        return ""

    def source(self, item, product):
        if item["source"]:
            return [dict(label="Ver en el manual: " + item["source"]["label"], url=item["source"]["url"])]
        return [dict(label="Ficha pública de " + product["name"], url=product["url"])]

    def next_item(self, item):
        own = self.items_of(self.by_program[item["product_id"]])
        same = [entry for entry in own if entry["module"] == item["module"]]
        place = next(number for number, entry in enumerate(same) if entry["id"] == item["id"])
        return same[place + 1] if place + 1 < len(same) else None

    def explain(self, item, lead=""):
        product = self.by_program[item["product_id"]]
        self.set_product(product)
        self.state.update(item=item["id"], module=item["module"])
        self.state.pop("step", None)
        related = [entry for entry in self.items_of(product) if entry["module"] == item["module"] and entry["id"] != item["id"]]
        text = [lead] if lead else []
        if item["summary"]:
            text.append(item["summary"])
        options = []
        if item["status"] == "verificada":
            if len(item["steps"]) > 2:
                options.append(("Guíame paso a paso", f"paso:{item['id']}:1"))
        elif item["status"] == "faltan_pasos":
            text.append("Aquí tienes lo que sí está documentado. La guía publicada no da todos los pasos y prefiero no inventarlos." if item["steps"] else
                        "La función está publicada, pero todavía no hay una guía pública con los pasos. Prefiero no inventarlos.")
            options += [("Pedir soporte", "solicitar:soporte")]
        else:
            text.append("No puedo confirmar que esta función esté incluida. Un asesor puede revisarlo contigo.")
            options += [("Hablar con un asesor", "solicitar:asesor")]
        if item["example"]:
            options.append(("Ver un ejemplo", f"ejemplo:{item['id']}"))
        following = self.next_item(item)
        if following:
            options.append(("Siguiente: " + following["name"], f"funcion:{following['id']}"))
        options += [(entry["name"], f"funcion:{entry['id']}") for entry in related if not following or entry["id"] != following["id"]][:2]
        options.append(("Volver al índice", "funciones:" + product["id"]))
        details = [("Necesitas", item["requirements"]), ("Quién puede hacerlo", item["permissions"]), ("Resultado", item["result"])] + [("Si pasa esto: " + problem, fix) for problem, fix in item["troubles"]]
        return self.answer("\n".join(text), options, here=f"funcion:{item['id']}", title=item["name"], steps=item["steps"], details=[dict(label=label, text=value) for label, value in details if value],
                           notice=self.version_notice(product, item) if item["steps"] else "", sources=self.source(item, product), product_name=product["name"])

    def step(self, item, number):
        product = self.by_program[item["product_id"]]
        total = len(item["steps"])
        if not total:
            return self.explain(item)
        number = max(1, min(number, total))
        self.set_product(product)
        self.state.update(item=item["id"], module=item["module"], step=number)
        options = [("Siguiente", f"paso:{item['id']}:{number + 1}")] if number < total else [("Ver un ejemplo", f"ejemplo:{item['id']}")] if item["example"] else []
        if number > 1:
            options.append(("Paso anterior", f"paso:{item['id']}:{number - 1}"))
        options += [("Ver todos los pasos", f"funcion:{item['id']}"), ("No encuentro ese botón", f"atasco:{item['id']}:{number}")]
        text = f"Paso {number} de {total}\n{item['steps'][number - 1]}" + (f"\n\nListo. {item['result']}".rstrip() if number == total else "")
        return self.answer(text, options, here=f"paso:{item['id']}:{number}", title=item["name"], notice=self.version_notice(product, item), sources=self.source(item, product))

    def example(self, item):
        product = self.by_program[item["product_id"]]
        self.set_product(product)
        self.state.update(item=item["id"], module=item["module"])
        if not item["example"]:
            return self.explain(item, "No hay un ejemplo publicado para esta función. Esto es lo que está documentado:")
        return self.answer("Ejemplo: " + item["example"], [("¿Cómo se hace?", f"funcion:{item['id']}"), ("Volver al índice", "funciones:" + product["id"]), ("Cotizar", "solicitar:cotizacion")],
                           here=f"ejemplo:{item['id']}", title=item["name"], sources=self.source(item, product))

    def stuck(self, item, number=0):
        product = self.by_program[item["product_id"]]
        self.set_product(product)
        self.state.update(item=item["id"], module=item["module"])
        text = []
        if number and item["steps"]:
            text.append(f"El paso {number} dice: {item['steps'][min(number, len(item['steps'])) - 1]}")
        text.append("Si no te aparece, revisa esto:")
        checks = [f"Que tu versión sea la {item['version']}." if item["version"] else "", f"Que tu usuario tenga permiso: {item['permissions']}." if item["permissions"] else "", item["requirements"]]
        checks += [f"{problem}: {fix}" for problem, fix in item["troubles"]]
        return self.answer("\n".join(text), [("Ver todos los pasos", f"funcion:{item['id']}"), ("Pedir soporte", "solicitar:soporte"), ("Volver al índice", "funciones:" + product["id"])], here=f"atasco:{item['id']}:{number}",
                           title=item["name"], steps=[], checks=[check.replace("..", ".") for check in checks if check] or ["Abre la página del manual y compara la pantalla con la tuya."], sources=self.source(item, product))

    def downloads(self, product=None):
        chosen = [product] if product else [entry for entry in self.products if entry["editions"]]
        if product:
            self.set_product(product)
        links = [dict(label=f"Descargar {entry['name']} {edition['version']} para {edition['platform_label']} ({edition['extension']})", url=edition["url"]) for entry in chosen for edition in entry["editions"]]
        if not links:
            return self.answer(f"{product['name']} no tiene ahora mismo un instalador publicado. Puedo registrar tu solicitud para que un asesor te confirme cómo obtenerlo." if product else "No hay descargas publicadas en este momento.",
                               [("Hablar con un asesor", "solicitar:asesor"), ("Ver funciones", "funciones"), ("Elegir programa", "elegir")], here="descargas" + (":" + product["id"] if product else ""), products=chosen if product else [])
        notice = "Descargar el instalador no incluye la licencia: la activación se gestiona aparte."
        text = "Estas son las descargas oficiales."
        if self.device == "ios":
            text = "Ninguna edición publicada funciona en iPhone o iPad. Estas son las descargas para otros equipos."
        elif product and self.device in ("windows", "android") and all(edition["platform"] != self.device for edition in product["editions"]):
            text = f"Desde aquí parece que usas {PLATFORMS[self.device]}, y {product['name']} está publicado para {', '.join(edition['platform_label'] for edition in product['editions'])}. Descárgalo en ese equipo."
        install = next((item for item in self.items_of(product) if item["name"].lower().startswith("instalar")), None) if product else None
        return self.answer(text, ([("Cómo instalarlo", f"funcion:{install['id']}")] if install else []) + [("Solicitar licencia", "solicitar:licencia"), ("Pedir soporte", "solicitar:soporte")],
                           here="descargas" + (":" + product["id"] if product else ""), links=links, notice=notice, sources=[dict(label="Centro de descargas", url="/descargas")], products=chosen if product else [])

    def request_form(self, kind):
        product, item = self.product, self.item(self.state.get("item"))
        platform = self.state.get("platform") or ""
        if product and not platform and len(product["platforms"]) == 1:
            platform = product["platforms"][0]
        summary = "; ".join(part for part in (f"Tema consultado: {item['name']}" if item else "", f"Versión: {self.state['version']}" if self.state.get("version") else "") if part)
        intro = {"cotizacion": "Completa estos datos y revisa el resumen antes de enviar. No calculo precios: el equipo prepara la cotización.",
                 "licencia": "Completa estos datos para solicitar la licencia. No escribas ninguna clave de licencia aquí.",
                 "soporte": "Cuéntame qué ocurre. Revisarás el resumen antes de enviarlo a soporte.",
                 "asesor": "Deja tus datos y un asesor revisará tu solicitud. También puedes escribir por WhatsApp."}[kind]
        return self.answer(intro, [], here="solicitar:" + kind, title=REQUESTS[kind], form=dict(kind=kind, product=product["id"] if product else "", platform=platform if platform in PLATFORMS else "", summary=summary,
                           products=[dict(id=entry["id"], name=entry["name"]) for entry in self.products]))

    def device_answer(self, product, platform):
        """«¿sirve en mi celular?» y cambios de equipo a mitad de la conversación."""
        name = {"ios": "iPhone o iPad"}.get(platform, PLATFORMS.get(platform, platform))
        if platform != "ios":
            self.state["platform"] = platform
        companion = [item for item in self.items_of(product) if item["platform"] == platform]
        if platform in {edition["platform"] for edition in product["editions"]} or (platform in product["platforms"] and not product["editions"]):
            edition = next((entry for entry in product["editions"] if entry["platform"] == platform), None)
            text = f"Sí. {product['name']} está publicado para {name}" + (f", versión {edition['version']}" + (f" ({edition['min_os']})" if edition["min_os"] else "") if edition else "") + "."
            return self.answer(text, self.product_actions(product), products=[product], sources=[dict(label="Ficha pública de " + product["name"], url=product["url"])])
        others = ", ".join(PLATFORMS.get(value, value) for value in product["platforms"]) or "otra plataforma"
        text, options = f"{product['name']} no tiene una edición publicada para {name}; está publicado para {others}.", []
        if companion:
            text += f" En {name} existe una aplicación complementaria: {companion[0]['summary']}"
            options += [(item["name"], f"funcion:{item['id']}") for item in companion[:2]]
        alternative = self.similar(product, platform)
        if alternative:
            text += f" Para {name}, la opción publicada más parecida es {alternative['name']}."
            options.append(("Cambiar a " + alternative["name"], "producto:" + alternative["id"]))
        return self.answer(text, options + [("Seguir con " + product["name"], "producto:" + product["id"]), ("Hablar con un asesor", "solicitar:asesor")], products=[product],
                           sources=[dict(label="Ficha pública de " + product["name"], url=product["url"])])

    def similar(self, product, platform):
        mine = {word for item in self.items_of(product) for word in stems(item["name"])}
        ranked = sorted(((len(mine & {word for item in self.items_of(other) for word in stems(item["name"])}), other) for other in self.products if other is not product and platform in other["platforms"]),
                        key=lambda pair: -pair[0])
        return ranked[0][1] if ranked and ranked[0][0] >= max(5, len(mine) * 0.35) else None

    def price(self, product):
        self.set_product(product)
        if product.get("price") is not None and product.get("currency"):
            text = f"El precio publicado de {product['name']} es {product['currency']} {product['price']}. Confirma las condiciones con un asesor."
        else:
            text = f"{product['name']} no tiene un precio publicado. Puedo registrar tu solicitud de cotización personalizada."
        return self.answer(text, [("Cotizar", "solicitar:cotizacion"), ("Ver funciones", "funciones:" + product["id"]), ("Descargar", "descargas:" + product["id"])], products=[product],
                           sources=[dict(label="Ficha pública de " + product["name"], url=product["url"])])

    def compare(self, first, second):
        rows = [("Para qué sirve", "main_function"), ("Tipo de negocio", "recommended_business"), ("Plataforma", "platform"), ("Características publicadas", "features"), ("Licencia", "license"), ("Estado comercial", "commercial_status")]
        value = lambda product, key: (" · ".join(product.get(key) or []) if isinstance(product.get(key), list) else product.get(key)) or "No publicado / no confirmado"
        return self.answer("Esta es la diferencia según la información publicada. ¿Con cuál seguimos?", [(product["name"], "producto:" + product["id"]) for product in (first, second)] + [("Cotizar", "solicitar:cotizacion")],
                           here=f"comparar:{first['id']}:{second['id']}", products=[first, second], comparison=[dict(label=label, values=[value(first, key), value(second, key)]) for label, key in rows],
                           sources=[dict(label="Ficha de " + product["name"], url=product["url"]) for product in (first, second)])

    # --- Detección -----------------------------------------------------------
    def named(self, query):
        """Productos nombrados. Con uno ya elegido, una palabra que también es función suya no lo cambia."""
        from assistant import normalize
        generic = {"afcyber", "enterprise", "empresarial", "android", "windows", "movil", "app", "sistema", "de", "e", "y", "pos", "solutions", "gestion", "inventario"}
        names = {product["id"]: [word for word in normalize(product["name"]).split() if word not in generic] for product in self.products}
        own = {word for item in self.items_of(self.product) for text, _ in phrases(item) for word in stems(text)}
        words, found = query.split(), []
        comparing = bool(COMPARE.search(query))
        for product in self.products:
            distinct = [word for word in names[product["id"]] if len(word) >= 4 and not any(word in other for key, other in names.items() if key != product["id"])]
            full = normalize(product["name"])
            place = query.find(full) if full in query else -1
            for word in distinct:
                if place >= 0:
                    break
                close = word if word in words else next(iter(get_close_matches(word, [entry for entry in words if len(entry) >= 5], 1, 0.84 if len(word) > 5 else 0.9)), None)
                if close and (comparing or not self.product or self.product is product or stem(word) not in own):
                    place = query.find(close)
            if place >= 0:
                found.append((place, product))
        return [product for _, product in sorted(found, key=lambda pair: pair[0])]

    def needs(self, query):
        words = []
        for word in query.split():
            words += [stem(value) for value in NEEDS.get(word, "").split()]
            if word not in STOP and word not in ANDROID | WINDOWS | IOS:
                words.append(stem(word))
        return list(dict.fromkeys(words))

    def match_products(self, needs):
        from enterprise_downloads import SECTORS
        sector = {key: name + " " + text for name, text, key in SECTORS}
        ranked = []
        ignored = {stem(word) for word in ("negocio", "control", "controlar", "empresa", "buscar", "busco", "llevar", "manejar", "digital", "local")}
        for product in self.products:
            strong = {word for text in [product["name"], sector.get(product["id"], ""), product.get("recommended_business", ""), *product.get("keywords", [])] for word in stems(text)}
            weak = {word for text in [product.get("description", ""), *product.get("features", []), *[item["name"] for item in self.items_of(product)]] for word in stems(text)}
            score = 0
            for word in needs:
                if word in ignored:
                    continue
                pool = strong | weak
                if word not in pool and len(word) >= 5:
                    word = next(iter(get_close_matches(word, pool, 1, 0.82)), word)
                score += 2 if word in strong else 1 if word in weak else 0
            if score:
                ranked.append((score, product))
        ranked.sort(key=lambda pair: -pair[0])
        return ranked

    def recommend(self, needs, platform=""):
        ranked = self.match_products(needs)
        if not ranked:
            return None
        if platform:
            fitting = [pair for pair in ranked if platform in pair[1]["platforms"]]
            if not fitting:
                self.state["need"] = needs[:8]
                return self.answer(f"No veo una edición publicada para {PLATFORMS.get(platform, 'ese equipo')} que cubra lo que describes. La opción publicada más cercana es {ranked[0][1]['name']}, para "
                                   f"{', '.join(PLATFORMS.get(value, value) for value in ranked[0][1]['platforms']) or 'otra plataforma'}.", [("Ver " + ranked[0][1]["name"], "producto:" + ranked[0][1]["id"])] + self.request_options(), products=[ranked[0][1]])
            ranked = fitting
        close = [product for score, product in ranked if score >= ranked[0][0] * 0.4]
        if not platform and len(close) > 1 and len({tuple(product["platforms"]) for product in close}) > 1:
            self.state["need"] = needs[:8]
            return self.answer("Te puedo ayudar con eso. ¿Lo vas a usar en una computadora o en el teléfono?", [("Computadora (Windows)", "plataforma:windows"), ("Teléfono o tableta (Android)", "plataforma:android")],
                               products=[ranked[0][1]], ask=True)
        product = ranked[0][1]
        self.set_product(product)
        if platform:
            self.state["platform"] = platform
        own = Search(self.items_of(product))
        matched = [item for score, item in own.rank(tuple(word for word in needs if word in own.seen))][:3] if own.items else []
        credit = next((item for item in self.items_of(product) if "credit" in needs and "crédito" in item["name"].lower() and "vender" in item["name"].lower()), None)
        if credit:
            matched = [credit] + [item for item in matched if item is not credit][:2]
        if matched:
            self.state.update(item=matched[0]["id"], module=matched[0]["module"])
        text = [f"Te recomiendo {product['name']}" + (f" para {PLATFORMS[platform]}" if platform else "") + "."]
        reasons = [item["name"][0].lower() + item["name"][1:] for item in matched] or product.get("features", [])[:3]
        if reasons:
            text.append("Por esto: " + "; ".join(reasons) + ".")
        elif product.get("main_function"):
            text.append(product["main_function"])
        if credit:
            text.append(credit["summary"])
            if credit["status"] != "verificada":
                text.append("Su guía publicada todavía no detalla todos los pasos del crédito.")
        alternative = next((entry for score, entry in self.match_products(needs) if entry is not product and score >= ranked[0][0] * 0.6), None)
        if alternative:
            text.append(f"Otra opción es {alternative['name']}, para {', '.join(PLATFORMS.get(value, value) for value in alternative['platforms']) or 'otra plataforma'}.")
        options = [("Cómo se hace: " + matched[0]["name"], f"funcion:{matched[0]['id']}")] if matched else []
        if matched and matched[0]["example"]:
            options.append(("Ver un ejemplo", f"ejemplo:{matched[0]['id']}"))
        options += [("Descargar", "descargas:" + product["id"]), ("Cotizar", "solicitar:cotizacion")]
        if alternative:
            options.append(("Comparar los dos", f"comparar:{product['id']}:{alternative['id']}"))
        return self.answer("\n".join(text), options, here="producto:" + product["id"], title=product["name"], products=[product], sources=[dict(label="Ficha pública de " + product["name"], url=product["url"])])

    # --- Entrada -------------------------------------------------------------
    def act(self, action):
        name, _, rest = action.partition(":")
        parts = rest.split(":") if rest else []
        product = self.by_id.get(parts[0]) if parts else self.product
        item = self.item(parts[0]) if parts and re.fullmatch(r"-?\d{1,12}", parts[0]) else None
        number = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() and len(parts[1]) < 4 else 0
        if name == "inicio":
            return self.welcome()
        if name == "reiniciar":
            self.state = {"page": self.state.get("page", "")}
            if self.page_product:
                self.set_product(self.page_product)
            return self.welcome()
        if name == "elegir":
            return self.choose()
        if name == "descargas":
            return self.downloads(product)
        if name == "solicitar" and rest in REQUESTS:
            return self.request_form(rest)
        if name == "plataforma" and rest in ("windows", "android"):
            return self.choose_platform(rest)
        if name == "funciones":
            return self.index(product) if product else self.answer("¿De qué programa quieres ver las funciones?", [(entry["name"], "funciones:" + entry["id"]) for entry in self.products], here="funciones")
        if name == "comparar" and len(parts) == 2 and parts[0] != parts[1] and all(part in self.by_id for part in parts):
            return self.compare(self.by_id[parts[0]], self.by_id[parts[1]])
        if parts and product:
            if name == "producto":
                return self.about(product)
            if name == "modulo":
                return self.module(product, number)
        if item:
            if name == "funcion":
                return self.explain(item)
            if name == "paso":
                return self.step(item, number)
            if name == "ejemplo":
                return self.example(item)
            if name == "atasco":
                return self.stuck(item, number)
        return self.answer("Esa opción ya no está publicada. Elige otra.", [("Elegir programa", "elegir"), ("Ver funciones", "funciones")], here="inicio")

    def choose_platform(self, platform):
        need, product = self.state.get("need"), self.product
        self.state["platform"] = platform
        if need:
            return self.recommend(need, platform) or self.unknown()
        if product:
            return self.device_answer(product, platform)
        fitting = [entry for entry in self.products if platform in entry["platforms"]]
        return self.answer(f"Estos programas están publicados para {PLATFORMS[platform]}. ¿Cuál quieres ver?", [(entry["name"], "producto:" + entry["id"]) for entry in fitting] or [("Elegir programa", "elegir")])

    def picked(self, query):
        """«la segunda», «2» o el texto de uno de los botones ofrecidos."""
        options = self.state.get("options") or []
        order = {"1": 0, "uno": 0, "la primera": 0, "el primero": 0, "primera": 0, "primero": 0, "2": 1, "dos": 1, "la segunda": 1, "el segundo": 1, "segunda": 1, "segundo": 1, "3": 2, "tres": 2, "la tercera": 2, "el tercero": 2}
        if query in order and order[query] < len(options):
            return options[order[query]][1]
        from assistant import normalize
        return next((action for label, action in options if normalize(label) == query), None)

    def follow_up(self, query):
        """Frases que solo se entienden por lo último que se explicó."""
        item = self.item(self.state.get("item"))
        if not item:
            if self.product and re.fullmatch(r"(y )?como (se hace|lo hago|se usa|funciona)|(dame |muestrame )?(un )?ejemplo", query):
                return self.index(self.product)
            return None
        step = self.state.get("step", 0)
        if re.fullmatch(r"(y )?(como (se hace|lo hago|es eso|se hace eso|hago eso|seria)|paso a paso|(dame|dime|muestrame) los pasos|los pasos|explicame( mejor| eso| los pasos)?)", query):
            return self.step(item, 1) if query.endswith("paso a paso") else self.explain(item)
        if re.fullmatch(r"(siguiente|continua|continuar|sigue|dale|proximo|listo|ok|ya|que sigue|y (luego|despues|ahora)( que)?)", query):
            if step and step < len(item["steps"]):
                return self.step(item, step + 1)
            following = self.next_item(item)
            return self.explain(following) if following and query in ("siguiente", "que sigue", "sigue", "continuar", "continua") else self.index(self.product)
        if re.fullmatch(r"(anterior|atras|vuelve|paso anterior)", query):
            return self.step(item, step - 1) if step > 1 else self.explain(item)
        if re.search(r"\bejemplo\b", query) and len(query.split()) <= 6:
            return self.example(item)
        if re.search(r"no (encuentro|veo|me sale|me aparece|aparece|me deja|tengo)( (ese|el|la|esa|este|esta|eso))*( (boton|opcion|pantalla|menu))?$|donde esta (ese|el) boton", query):
            return self.stuck(item, step)
        return None

    def handle(self, message="", action=""):
        from assistant import normalize
        if action:
            return self.act(action[:240])
        query = normalize(message)
        if KEY.search(message.upper()) and re.search(r"\d", message) and not re.search(r"\bAFC-|\bSOP-", message.upper()):
            return self.answer("Parece una clave de licencia. No la compartas en el chat: soporte no la necesita completa. Dime qué problema tienes con la activación.", [("Pedir soporte", "solicitar:soporte")])
        if re.search(r"\b(AFC|SOP)-\d{4}-\d+", message.upper()) or re.search(r"(estado|como va|seguimiento) .*(solicitud|cotizacion|caso|ticket de soporte)", query):
            return self.answer("Por seguridad no puedo mostrar aquí el estado de una solicitud, ni siquiera con su número. El equipo te lo confirma por el correo o teléfono que registraste.", [("Hablar con un asesor", "solicitar:asesor")],
                               links=[dict(label="Contacto", url="/contacto")])
        if SECRET.search(query):
            return self.answer(self.fallback, self.request_options(), links=[dict(label="Contacto", url="/contacto")])
        if re.fullmatch(r"(empezar|empecemos|comenzar) de nuevo|reiniciar|borrar conversacion|inicio", query):
            return self.act("reiniciar")
        choice = self.picked(query)
        if choice:
            return self.act(choice)
        if re.fullmatch(r"(hola|buenas|buenos dias|buen dia|buenas (tardes|noches)|saludos|klk|que lo que|hey)( .{0,20})?", query) and len(query.split()) <= 4 and not self.named(query):
            return self.welcome()
        if re.fullmatch(r"(muchas )?gracias.{0,25}|perfecto|excelente|entendido", query):
            return self.answer("¡Con gusto! ¿Te ayudo con algo más?", [("Ver funciones", "funciones"), ("Elegir programa", "elegir"), ("Cotizar", "solicitar:cotizacion")])
        version = re.search(r"\bversion (\d+(?:\.\d+){1,3})", message.lower().replace("versión", "version"))
        followed = self.follow_up(query)
        if followed:
            return followed
        result = self.catalog_question(query)
        if result:
            return result
        previous = self.product
        named = self.named(query)
        if len(named) > 1 and (COMPARE.search(query) or re.search(r"\b(mejor|o el|o la)\b", query)):
            return self.compare(*named[:2])
        if COMPARE.search(query) and not named[1:]:
            return self.answer("¿Qué programas quieres comparar? Escribe sus dos nombres.", [(product["name"], "producto:" + product["id"]) for product in self.products])
        if named:
            self.set_product(named[0])
        if version:
            self.state["version"] = version.group(1)
        platform = platform_in(query)
        howto = bool(HOWTO.search(query))
        product = self.product
        bare = tuple(word for word in stems(message) if not named or word not in stems(named[0]["name"]))
        result = self.request_question(query, howto, product)
        if result:
            return result
        if version and len(bare) <= 3 and not howto and product:
            versions = {edition["version"] for edition in product["editions"]}
            mine = version.group(1)
            text = f"Anotado: usas la versión {mine} de {product['name']}." + (f" La versión publicada ahora es la {', '.join(sorted(versions))}." if versions and mine not in versions else "")
            return self.answer(text + " ¿Qué quieres hacer?", self.starter(product)[1] + self.product_actions(product), products=[product])
        need = self.state.get("need")
        if need and platform in ("windows", "android") and len(query.split()) <= 8:
            return self.choose_platform(platform)
        if need and platform == "ios":
            return self.answer("Ninguno de los programas publicados tiene edición para iPhone o iPad. ¿Tienes una computadora con Windows o un equipo Android?", [("Computadora (Windows)", "plataforma:windows"), ("Teléfono o tableta (Android)", "plataforma:android")])
        looking = bool(re.search(r"\b(tengo|busco|recomiend\w*|me sirve|necesito|quiero|vendo|soy|administro|algo para|programa (para|de)|sistema (para|de))\b", query))
        own = Search(self.items_of(product)) if product else None
        hits = own.rank(bare, self.state.get("module"), platform or self.state.get("platform", ""), 0.35 if query.startswith("y ") else 0.1) if own else []
        best = hits[0][0] if hits else 0
        if product and platform and not howto and (len(bare) <= 1 or re.search(r"\b(sirve|funciona|corre|disponible)\b", query)):
            return self.device_answer(product, platform)
        unlisted = next((UNLISTED[word] for word in query.split() if word in UNLISTED), None)
        if unlisted and not any(stem("botellones") in stems(" ".join([entry["name"], entry.get("description") or "", *entry.get("keywords", [])])) for entry in self.products):
            return self.unknown(message, f"En el catálogo público no hay ahora mismo un programa específico para {unlisted}. Si me cuentas qué necesitas controlar, un asesor puede revisarlo contigo.")
        if product and platform and re.search(r"\b(sirve|funciona|corre|disponible|hay|existe|usarlo|usar|usa|instalarlo|tienen?|version|edicion|en|para|cambi\w+)\b", query) and best < 0.85 and not howto:
            return self.device_answer(product, platform)
        if product and re.search(r"\bplataformas?\b|que (equipo|dispositivo)|en que (funciona|corre)", query) and best < 0.85:
            answer = self.about(product)
            return answer
        if looking and not howto and not named and (not product or re.search(r"\b(tengo un|tengo una|busco|recomiend\w*|otro programa|programa para|sistema para)\b", query)):
            needs = self.needs(query)
            if platform:
                self.state["platform"] = platform
            result = self.recommend(needs, platform)
            if result:
                return result
            if re.search(r"\b(programa|sistema|algo) para\b", query):
                return self.unknown(message, "No veo en el catálogo público un programa para eso. Puedo mostrarte los que hay o pasar tu caso a un asesor.")
        if best < 0.85 and not howto:
            from assistant import service_named
            if service_named(query):
                return self.company_question(query)
        if best >= 0.6:
            return self.found(hits, message)
        if named and (not bare or (len(bare) == 1 and not howto and previous is not product)):
            return self.about(product)
        if product:
            result = self.product_faq(product, query) or (self.about(product) if re.search(r"\b(que hace|que es|para que sirve|caracteristicas?|beneficios?|requisitos?|licencia|disponib\w+)\b", query) else None)
            if result:
                return result
            if hits and best >= 0.5 and (howto or len(bare) <= 3):
                return self.found(hits, message)
        result = self.company_question(query)
        if result:
            return result
        if not product:
            result = self.everywhere(query, bare, howto)
            if result:
                return result
        if looking and not howto:
            result = self.recommend(self.needs(query), platform)
            if result:
                return result
        passage = self.passage(stems(message), product)
        if passage:
            return passage
        if product:
            return self.unknown(message, f"No tengo información suficiente en las guías publicadas de {product['name']} para responder eso con seguridad. Puedes buscarlo en el índice o pedir ayuda al equipo.")
        return self.unknown(message)

    def found(self, hits, message):
        best = hits[0][0]
        rivals = [item for score, item in hits if score >= best - 0.03][:4]
        if len(rivals) > 1:
            return self.answer("¿Cuál de estas te describe mejor lo que quieres hacer?", [(item["name"], f"funcion:{item['id']}") for item in rivals], ask=True)
        return self.explain(hits[0][1])

    def everywhere(self, query, bare, howto):
        """Sin programa elegido: si la función existe en varios, se pregunta en cuál."""
        hits = Search(self.items).rank(bare, platform=platform_in(query))
        hits = [pair for pair in hits if pair[0] >= 0.68]
        if not hits:
            return None
        best = {}
        for score, item in hits:
            best.setdefault(item["product_id"], (score, item))
        close = [pair for pair in best.values() if pair[0] >= hits[0][0] - 0.2]
        wanted = platform_in(query)
        if wanted:
            close = [pair for pair in close if pair[1]["platform"] == wanted] or close
        if len(close) == 1:
            item = close[0][1]
            return self.explain(item, f"Esto es en {self.by_program[item['product_id']]['name']}.")
        return self.answer("Eso se puede hacer en más de un programa. ¿Cuál usas?", [(self.by_program[item["product_id"]]["name"], f"funcion:{item['id']}") for _, item in close], ask=True)

    def passage(self, bare, product):
        """Última consulta documental: cita la página pública que contiene casi todas las palabras."""
        words = [word for word in bare if len(word) >= 4]
        if len(words) < 2:
            return None
        best = None
        for page in manual_passages([product] if product else self.products):
            for line in page["text"].splitlines():
                hit = len(set(words) & set(stems(line)))
                if hit >= 2 and hit / len(words) >= 0.66 and (best is None or hit > best[0]):
                    best = (hit, line, page)
        if not best:
            return None
        _, line, page = best
        self.unanswered = True
        return self.answer(f"No tengo esa función explicada paso a paso, pero la guía publicada dice: «{line[:300]}»", [("Ver funciones", "funciones"), ("Pedir soporte", "solicitar:soporte")],
                           sources=[dict(label=f"Ver en el manual: {page['title']}, página {page['page']}", url=page["url"])])

    def product_faq(self, product, query):
        best = max(((SequenceMatcher(None, query, faq_text(faq)).ratio() + 0.12 * len(set(stems(query)) & set(stems(faq["question"]))), faq) for faq in product.get("faqs") or []), key=lambda pair: pair[0], default=(0, None))
        if best[0] < 0.75:
            return None
        return self.answer(best[1]["answer"], [("Ver funciones", "funciones:" + product["id"]), ("Pedir soporte", "solicitar:soporte")], title=best[1]["question"], products=[product],
                           sources=[dict(label="Preguntas frecuentes de " + product["name"], url=product["url"])])

    def catalog_question(self, query):
        if query.startswith("categoria "):
            chosen = [product for product in self.products if normalize_category(product) == query.removeprefix("categoria ")]
            return self.answer("Esto es lo publicado en esa categoría.", [(product["name"], "producto:" + product["id"]) for product in chosen] or [("Elegir programa", "elegir")], products=chosen)
        if query in {"productos", "nuestros productos", "explorar productos", "catalogo", "catalogo de productos", "programas", "elegir programa", "que programas tienen", "que venden", "que productos tienen", "que tienen"}:
            return self.choose()
        if query in {"planes", "planes y precios", "paquetes", "precios de planes"}:
            from assistant import knowledge
            plans = knowledge()["plans"]
            return self.answer("Planes publicados:\n" + "\n".join(f"{plan['name']}: {plan['price']}. {plan['description']}" for plan in plans) if plans else "No hay planes publicados.", self.request_options(), sources=[dict(label="Planes", url="/servicios#planes")])
        if query == "ver funciones" or re.search(r"\b(todas las funciones|que funciones|cuales funciones|que modulos|modulos|que (puedo|se puede) hacer|que mas hace)\b", query):
            named = self.named(query)
            return self.act("funciones:" + named[0]["id"] if named else "funciones")
        return None

    def request_question(self, query, howto, product):
        if re.search(r"\b(hablar|comunicar\w*|contactar|escribir\w*)\b.*\b(asesor|persona|alguien|humano|vendedor|ustedes)\b|^asesor$", query):
            return self.request_form("asesor")
        if howto and product and re.search(r"cotiza|soport|licenci", query):
            return None
        if re.search(r"\b(quiero|necesito|solicitar|pedir|hacer|dame|solicito)\b.*\b(cotizacion|presupuesto)\b|\bcotizar\b|^(cotizacion|presupuesto|cotizame)$", query):
            return self.request_form("cotizacion")
        if re.search(r"\b(comprar|quiero|necesito|solicitar|adquirir|pedir|conseguir|obtener)\b.*\blicencias?\b|\b(quiero|como puedo) (comprar|adquirir)\w*\b", query):
            return self.request_form("licencia")
        if re.search(r"\b(necesito|quiero|pedir|solicitar|hablar con|contactar)\b.*\bsoporte\b|\breportar un (problema|error|fallo)\b", query) or (product and query in {"soporte", "soporte tecnico"}):
            return self.request_form("soporte")
        if re.search(r"\b(descarg\w+|bajar(lo|la)?|instalador|apk|exe)\b", query) and not re.search(r"\bcomo (se )?instal", query):
            return self.downloads(product)
        if re.search(r"\bcuanto (cuesta|vale|sale|es|cobran)\b|\bque precio\b|\bprecios?\b|\bcuesta\b", query) and not howto:
            if product:
                return self.price(product)
            return self.answer("No tengo información suficiente para darte un precio sin saber el programa. ¿Cuál te interesa?", [(entry["name"], "producto:" + entry["id"]) for entry in self.products] + [("Cotizar", "solicitar:cotizacion")],
                               links=[dict(label="Planes publicados", url="/servicios#planes")])
        return None

    def company_question(self, query):
        from assistant import company_answer
        found = company_answer(query)
        if not found:
            return None
        options = [("Pedir soporte", "solicitar:soporte")] if "soporte" in query else []
        return self.answer(found["text"], options + ([("Cotizar", "solicitar:cotizacion"), ("Hablar con un asesor", "solicitar:asesor")]), services=found.get("services", []), sources=found["sources"])


def faq_text(faq):
    from assistant import normalize
    return normalize(faq["question"])


def normalize_category(product):
    from assistant import normalize
    return normalize(product["category"])
