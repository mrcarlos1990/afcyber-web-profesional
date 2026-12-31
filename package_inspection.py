"""Inspección en servidor de instaladores: estructura, identidad, firma y arquitectura.

No ejecuta nunca el paquete. En APK verifica la firma v2/v3 completa (resumen del
contenido y firma del certificado), por lo que no necesita Java ni apksigner.
"""
import hashlib
import re
import struct
import zipfile
from pathlib import Path, PurePosixPath

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa

PLATFORMS = {
    "android": {
        "label": "Android",
        "extensions": {"apk"},
        "mime": {"apk": "application/vnd.android.package-archive"},
        "architectures": {"universal": "Universal", "arm64": "ARM de 64 bits", "arm": "ARM de 32 bits"},
    },
    "windows": {
        "label": "Windows",
        "extensions": {"exe", "msi"},
        "mime": {"exe": "application/vnd.microsoft.portable-executable", "msi": "application/x-msi"},
        "architectures": {"x64": "64 bits", "x86": "32 bits", "arm64": "ARM de 64 bits"},
    },
}

# Herramientas internas y compilaciones de prueba que jamás se distribuyen.
FORBIDDEN = re.compile(
    r"licen[sc]e[\W_]*manager|master[\W_]*activation|key[\W_]*gen|generador[\W_]*(de[\W_]*)?licencia|"
    r"emisor[\W_]*(de[\W_]*)?licencia|b[oó]veda|(^|[\W_])(debug|unsigned|desarrollador|privado|interno|qa)([\W_]|$)",
    re.I,
)
ANDROID_VERSIONS = {
    21: "5.0", 22: "5.1", 23: "6.0", 24: "7.0", 25: "7.1", 26: "8.0", 27: "8.1", 28: "9", 29: "10",
    30: "11", 31: "12", 32: "12L", 33: "13", 34: "14", 35: "15", 36: "16",
}


class PackageError(ValueError):
    """Motivo comprensible por el que un archivo no se admite."""


def android_label(sdk):
    if not sdk:
        return ""
    return f"Android {ANDROID_VERSIONS[sdk]} o superior" if sdk in ANDROID_VERSIONS else f"Android con API {sdk} o superior"


def is_forbidden_name(*values):
    return any(FORBIDDEN.search(value or "") for value in values)


def sha256_path(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def inspect_package(path, filename, platform, version):
    """Devuelve los datos comprobados del paquete o lanza PackageError."""
    rules = PLATFORMS.get(platform)
    if not rules:
        raise PackageError("Elige Android o Windows.")
    extension = Path(filename).suffix.lower().lstrip(".")
    if extension not in rules["extensions"]:
        allowed = " o ".join("." + item for item in sorted(rules["extensions"]))
        raise PackageError(f"Para {rules['label']} se admite {allowed}. El archivo recibido es «{filename}».")
    if is_forbidden_name(filename):
        raise PackageError("El nombre corresponde a una herramienta interna o a una compilación de prueba. No se puede distribuir.")
    if Path(path).stat().st_size < 64:
        raise PackageError("El archivo está vacío o incompleto.")
    info = _inspect_apk(path) if extension == "apk" else _inspect_msi(path) if extension == "msi" else _inspect_exe(path)
    if is_forbidden_name(info.get("package_id"), info.get("product_name")):
        raise PackageError("El contenido corresponde a una herramienta interna o a una compilación de prueba. No se puede distribuir.")
    found = info.get("version_name")
    if extension == "apk" and found != version:
        raise PackageError(f"El APK declara la versión {found or 'sin indicar'}, pero escribiste {version}. Corrige la versión o el archivo.")
    if extension == "exe" and found and not _same_version(found, version):
        info["warnings"].append(f"El instalador declara la versión {found} y escribiste {version}. Compruébalo antes de publicar.")
    info["mime_type"] = rules["mime"][extension]
    info["extension"] = extension
    return info


def _same_version(left, right):
    def parts(value):
        numbers = [int(n) for n in re.findall(r"\d+", value)[:4]]
        while numbers and numbers[-1] == 0:
            numbers.pop()
        return numbers
    return parts(left) == parts(right)


# --- Android ---------------------------------------------------------------

def _inspect_apk(path):
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise PackageError("El APK contiene entradas duplicadas.")
            if any(PurePosixPath(n).is_absolute() or ".." in PurePosixPath(n).parts or "\\" in n for n in names):
                raise PackageError("El APK contiene rutas internas no permitidas.")
            if "AndroidManifest.xml" not in names or not any(re.fullmatch(r"classes\d*\.dex", n) for n in names):
                raise PackageError("El archivo no contiene una aplicación Android completa.")
            if archive.getinfo("AndroidManifest.xml").file_size > 8 * 1024 * 1024:
                raise PackageError("El manifiesto del APK tiene un tamaño inesperado.")
            manifest = _read_manifest(archive.read("AndroidManifest.xml"))
            abis = sorted({n.split("/")[1] for n in names if n.startswith("lib/") and n.count("/") >= 2})
    except (OSError, zipfile.BadZipFile, struct.error, IndexError, UnicodeDecodeError) as exc:
        raise PackageError("El APK está dañado o incompleto.") from exc
    if manifest.get("debuggable"):
        raise PackageError("Es un APK de depuración. Genera la compilación de distribución.")
    if not manifest.get("package"):
        raise PackageError("El APK no declara su identificador de paquete.")
    certificate, subject, scheme = _verify_apk_signature(path)
    if "android debug" in subject.lower():
        raise PackageError("El APK está firmado con el certificado de depuración de Android.")
    return {
        "package_id": manifest["package"], "version_name": manifest.get("version_name", ""),
        "version_code": manifest.get("version_code"), "min_os": android_label(manifest.get("min_sdk")),
        "min_sdk": manifest.get("min_sdk"), "abis": abis, "product_name": "",
        "signature_status": "verificada", "signature_detail": f"Firma de Android {scheme} comprobada",
        "signer_sha256": certificate, "signer_name": subject, "warnings": [],
    }


def _read_manifest(data):
    """Lee lo imprescindible del AndroidManifest binario (AXML)."""
    if struct.unpack_from("<H", data, 0)[0] != 0x0003:
        raise PackageError("El manifiesto del APK no tiene el formato binario de Android.")
    strings, resources, result, offset = [], [], {}, 8
    while offset + 8 <= len(data):
        kind, header, size = struct.unpack_from("<HHI", data, offset)
        if size < 8 or offset + size > len(data):
            break
        if kind == 0x0001:
            strings = _read_strings(data, offset)
        elif kind == 0x0180:
            resources = list(struct.unpack_from(f"<{(size - header) // 4}I", data, offset + header))
        elif kind == 0x0102:
            body = offset + header
            name = strings[struct.unpack_from("<I", data, body + 4)[0]]
            start, step, count = struct.unpack_from("<HHH", data, body + 8)
            if name in {"manifest", "uses-sdk", "application"}:
                for index in range(count):
                    _, key, raw, _, _, value_type, value = struct.unpack_from("<IIIHBBI", data, body + start + index * step)
                    resource = resources[key] if key < len(resources) else 0
                    text = strings[value] if value_type == 3 and value < len(strings) else None
                    if name == "manifest" and strings[key] == "package" and not resource:
                        result["package"] = text or ""
                    elif resource == 0x0101021B and name == "manifest":
                        result["version_code"] = value
                    elif resource == 0x0101021C and name == "manifest":
                        result["version_name"] = text or ""
                    elif resource == 0x0101020C and name == "uses-sdk":
                        result["min_sdk"] = value
                    elif resource == 0x0101000F and name == "application":
                        result["debuggable"] = bool(value)
        offset += size
    return result


def _read_strings(data, base):
    header = struct.unpack_from("<H", data, base + 2)[0]
    count, _, flags, start, _ = struct.unpack_from("<IIIII", data, base + 8)
    offsets = struct.unpack_from(f"<{count}I", data, base + header)
    result = []
    for item in offsets:
        position = base + start + item
        if flags & 0x100:
            position += 2 if data[position] & 0x80 else 1
            length = data[position]
            position += 1
            if length & 0x80:
                length = ((length & 0x7F) << 8) | data[position]
                position += 1
            result.append(data[position:position + length].decode("utf-8", "replace"))
        else:
            length = struct.unpack_from("<H", data, position)[0]
            position += 2
            if length & 0x8000:
                length = ((length & 0x7FFF) << 16) | struct.unpack_from("<H", data, position)[0]
                position += 2
            result.append(data[position:position + length * 2].decode("utf-16-le", "replace"))
    return result


def _take(data, offset=0):
    size = struct.unpack_from("<I", data, offset)[0]
    end = offset + 4 + size
    if end > len(data):
        raise PackageError("El bloque de firma del APK está dañado.")
    return data[offset + 4:end], end


def _sequence(data):
    offset, items = 0, []
    while offset < len(data):
        item, offset = _take(data, offset)
        items.append(item)
    return items


SIGNATURES = {
    0x0101: ("pss", hashes.SHA256, 32), 0x0102: ("pss", hashes.SHA512, 64),
    0x0103: ("pkcs1", hashes.SHA256, None), 0x0104: ("pkcs1", hashes.SHA512, None),
    0x0201: ("ec", hashes.SHA256, None), 0x0202: ("ec", hashes.SHA512, None),
}


def _verify_apk_signature(path):
    try:
        with Path(path).open("rb") as handle:
            handle.seek(0, 2)
            total = handle.tell()
            tail_size = min(total, 65557)
            handle.seek(total - tail_size)
            tail = handle.read()
            marker = tail.rfind(b"PK\x05\x06")
            if marker < 0:
                raise PackageError("El APK está incompleto.")
            eocd_offset = total - tail_size + marker
            eocd = tail[marker:]
            directory = struct.unpack_from("<I", eocd, 16)[0]
            handle.seek(directory - 24)
            footer = handle.read(24)
            if footer[8:] != b"APK Sig Block 42":
                raise PackageError("El APK no tiene una firma moderna de Android (v2 o superior).")
            block_size = struct.unpack_from("<Q", footer)[0]
            block_start = directory - block_size - 8
            if not 0 < block_start < directory or block_size > 32 * 1024 * 1024:
                raise PackageError("El bloque de firma del APK está dañado.")
            handle.seek(block_start + 8)
            pairs, offset, schemes = handle.read(block_size - 24), 0, {}
            while offset + 12 <= len(pairs):
                length, identifier = struct.unpack_from("<QI", pairs, offset)
                schemes[identifier] = pairs[offset + 12:offset + 8 + length]
                offset += 8 + length
            scheme, block = next(((name, schemes[key]) for key, name in ((0xF05368C0, "v3"), (0x7109871A, "v2")) if key in schemes), (None, None))
            if block is None:
                raise PackageError("El APK no tiene una firma moderna de Android (v2 o superior).")
            signers = _sequence(_take(block)[0])
            if len(signers) != 1:
                raise PackageError("El APK debe tener exactamente un firmante.")
            sections = [(0, block_start), (directory, eocd_offset)]
            patched = eocd[:16] + struct.pack("<I", block_start) + eocd[20:]
            return _verify_signer(handle, signers[0], sections, patched, scheme)
    except (OSError, struct.error, ValueError) as exc:
        if isinstance(exc, PackageError):
            raise
        raise PackageError("No se pudo leer la firma del APK.") from exc


def _verify_signer(handle, signer, sections, eocd, scheme):
    signed, offset = _take(signer)
    if scheme == "v3":
        offset += 8
    signatures, offset = _take(signer, offset)
    public_key, _ = _take(signer, offset)
    digests, offset = _take(signed)
    certificates, _ = _take(signed, offset)
    certificate = _sequence(certificates)[0]
    parsed = x509.load_der_x509_certificate(certificate)
    key = parsed.public_key()
    encoded = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    if encoded != public_key:
        raise PackageError("La clave del APK no corresponde a su certificado.")
    expected = {struct.unpack_from("<I", item)[0]: _take(item, 4)[0] for item in _sequence(digests)}
    verified = 0
    for item in _sequence(signatures):
        algorithm = struct.unpack_from("<I", item)[0]
        if algorithm not in SIGNATURES:
            continue
        mode, hash_type, salt = SIGNATURES[algorithm]
        signature = _take(item, 4)[0]
        try:
            if mode == "ec" and isinstance(key, ec.EllipticCurvePublicKey):
                key.verify(signature, signed, ec.ECDSA(hash_type()))
            elif mode != "ec" and isinstance(key, rsa.RSAPublicKey):
                scheme_padding = padding.PSS(padding.MGF1(hash_type()), salt) if mode == "pss" else padding.PKCS1v15()
                key.verify(signature, signed, scheme_padding, hash_type())
            else:
                raise PackageError("El algoritmo de firma no corresponde al certificado.")
        except InvalidSignature as exc:
            raise PackageError("La firma del APK no es válida.") from exc
        if _content_digest(handle, sections, eocd, hash_type.name) != expected.get(algorithm):
            raise PackageError("El APK fue modificado después de firmarse.")
        verified += 1
    if not verified:
        raise PackageError("El APK usa un algoritmo de firma no admitido.")
    return hashlib.sha256(certificate).hexdigest(), parsed.subject.rfc4514_string()[:300], scheme


def _content_digest(handle, sections, eocd, name):
    chunks = []
    for start, end in sections:
        handle.seek(start)
        remaining = end - start
        while remaining > 0:
            chunk = handle.read(min(1048576, remaining))
            if not chunk:
                raise PackageError("El APK está incompleto.")
            remaining -= len(chunk)
            chunks.append(hashlib.new(name, b"\xa5" + struct.pack("<I", len(chunk)) + chunk).digest())
    chunks.append(hashlib.new(name, b"\xa5" + struct.pack("<I", len(eocd)) + eocd).digest())
    return hashlib.new(name, b"\x5a" + struct.pack("<I", len(chunks)) + b"".join(chunks)).digest()


# --- Windows ---------------------------------------------------------------

def _inspect_exe(path):
    size = Path(path).stat().st_size
    try:
        with Path(path).open("rb") as handle:
            if handle.read(2) != b"MZ":
                raise PackageError("El contenido no es un programa de Windows.")
            handle.seek(0x3C)
            offset = struct.unpack("<I", handle.read(4))[0]
            handle.seek(offset)
            header = handle.read(24)
            if header[:4] != b"PE\0\0":
                raise PackageError("El contenido no es un programa de Windows válido.")
            machine, sections = struct.unpack_from("<HH", header, 4)
            optional_size, characteristics = struct.unpack_from("<HH", header, 20)
            optional = handle.read(optional_size)
            if characteristics & 0x2000 or not characteristics & 0x0002:
                raise PackageError("El archivo es una biblioteca, no un instalador.")
            pe64 = struct.unpack_from("<H", optional)[0] == 0x20B
            certificate_offset, certificate_size = struct.unpack_from("<II", optional, (112 if pe64 else 96) + 32)
            table = handle.read(sections * 40)
            version, product = "", ""
            for index in range(sections):
                raw_size, raw_offset = struct.unpack_from("<II", table, index * 40 + 16)
                if raw_offset + raw_size > size:
                    raise PackageError("El instalador está incompleto.")
                if table[index * 40:index * 40 + 8].rstrip(b"\0") == b".rsrc":
                    handle.seek(raw_offset)
                    version, product = _version_resource(handle.read(min(raw_size, 16 * 1024 * 1024)))
            if certificate_size and certificate_offset + certificate_size > size:
                raise PackageError("El instalador está incompleto.")
    except (OSError, struct.error) as exc:
        raise PackageError("El instalador está dañado o incompleto.") from exc
    signed = certificate_size > 0
    return {
        "package_id": "", "version_name": version, "version_code": None, "min_os": "", "abis": [], "product_name": product,
        "loader_architecture": {0x14C: "x86", 0x8664: "x64", 0xAA64: "arm64"}.get(machine, "desconocida"),
        "signature_status": "presente" if signed else "sin_firma",
        "signature_detail": "Incluye firma Authenticode; valida al editor en Windows antes de publicar." if signed else "Sin firma digital de código",
        "signer_sha256": None, "signer_name": "",
        "warnings": [] if signed else ["El instalador no tiene firma digital de código. La web lo indicará."],
    }


def _version_resource(data):
    version, product = "", ""
    marker = data.find(b"\xbd\x04\xef\xfe")
    if marker >= 0 and marker + 24 <= len(data):
        high, low = struct.unpack_from("<II", data, marker + 16)
        version = f"{high >> 16}.{high & 0xFFFF}.{low >> 16}.{low & 0xFFFF}"
        if version == "0.0.0.0":
            version = ""
    key = "ProductName\0".encode("utf-16-le")
    marker = data.find(key)
    if marker >= 0:
        text = data[marker + len(key):marker + len(key) + 260].decode("utf-16-le", "ignore").lstrip("\0")
        product = text.split("\0", 1)[0].strip()[:120]
    return version, product


def _inspect_msi(path):
    with Path(path).open("rb") as handle:
        if handle.read(8) != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            raise PackageError("El contenido no es un instalador MSI de Windows.")
    return {
        "package_id": "", "version_name": "", "version_code": None, "min_os": "", "abis": [], "product_name": "",
        "signature_status": "sin_comprobar", "signature_detail": "Firma digital sin comprobar en el servidor",
        "signer_sha256": None, "signer_name": "",
        "warnings": ["La versión y la firma de un MSI se comprueban en Windows antes de publicar."],
    }
