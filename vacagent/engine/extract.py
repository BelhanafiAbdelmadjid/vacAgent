"""Lecture bornée d'un fichier. Les extraits et visuels ne vivent que pendant sa décision."""

import codecs
import io
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from math import ceil
from pathlib import Path
from typing import Literal
from zipfile import ZipFile

from .state import Stamp
from .tools import read_bytes
from .vision import UnsupportedImage, Visual, image_format

MAX_BYTES = 24 * 1024 * 1024
MAX_CHARS = 4000  # taille d'un bloc transmis au modèle
MAX_TEXT = 24 * MAX_CHARS
MAX_PAGES = 60
MAX_VISUALS = 24
MAX_XML = 4 * 1024 * 1024


@dataclass(frozen=True)
class Reading:
    status: str
    excerpt: str = field(default="", repr=False)
    error: Literal["access", "format"] | None = None
    visuals: tuple[Visual, ...] = field(default=(), repr=False)


def _document(label: str, text: str, visuals: tuple[Visual, ...] = ()) -> Reading:
    text = text.strip()
    if not text and not visuals:
        return Reading(f"{label} sans texte ni image exploitable (aucun OCR possible)")
    if len(text) > MAX_TEXT:
        return Reading(f"{label} trop long (> {MAX_TEXT} caractères), lecture incomplète.")
    if _SECRET.search(text):
        return Reading("Secret potentiel détecté, contenu non transmis au modèle.")
    if len(visuals) > MAX_VISUALS:
        return Reading(f"{label} trop volumineux (> {MAX_VISUALS} visuels).")
    if len(text) > MAX_CHARS:
        label += f" · {ceil(len(text) / MAX_CHARS)} blocs de texte"
    return Reading(label, text, visuals=visuals)


def _pdf(data: bytes) -> Reading:
    from pypdf import PdfReader

    pdf = PdfReader(io.BytesIO(data), strict=True)
    if pdf.is_encrypted:
        return Reading("PDF chiffré, lecture impossible", error="format")
    count = len(pdf.pages)
    if count > MAX_PAGES:
        return Reading(f"PDF trop volumineux ({count} pages, limite de {MAX_PAGES}).")
    texts, visuals = [], []
    for index, page in enumerate(pdf.pages):
        text = page.extract_text().strip()
        if text:
            texts.append(f"[Page {index + 1}]\n{text}" if count > 1 else text)
        # Une page peut contenir à la fois un en-tête texte et un document scanné.
        if len(page.images) or (not text and "/Contents" in page):
            visuals.append(Visual(data, page=index))
    label = f"PDF · {count} page(s), dont {len(visuals)} visuelle(s)"
    return _document(label, "\n\n".join(texts), tuple(visuals))


def _office(data: bytes) -> Reading:
    with ZipFile(io.BytesIO(data)) as archive:
        for name, label in (("word/document.xml", "DOCX"), ("content.xml", "OpenDocument")):
            if name not in archive.namelist():
                continue
            if archive.getinfo(name).file_size > MAX_XML:
                return Reading("XML décompressé trop volumineux")
            with archive.open(name) as part:
                xml = part.read(MAX_XML + 1)
            if len(xml) > MAX_XML or b"<!DOCTYPE" in xml.upper() or b"\0" in xml:
                return Reading("XML non pris en charge")
            doc = ET.fromstring(xml)
            paragraphs = ("".join(p.itertext()) for p in doc.iter() if p.tag.split("}")[-1] == "p")
            pictures = [
                entry
                for entry in archive.infolist()
                if entry.filename.startswith(("word/media/", "Pictures/")) and not entry.is_dir()
            ]
            if len(pictures) > MAX_VISUALS or sum(p.file_size for p in pictures) > MAX_BYTES:
                return Reading(f"{label} trop volumineux, lecture des images incomplète.")
            visuals = []
            for picture in pictures:
                raw = archive.read(picture)
                if image_format(raw) is None:
                    return Reading(f"{label} avec média intégré non pris en charge.")
                visuals.append(Visual(raw))
            if visuals:
                label += f" · {len(visuals)} image(s) intégrée(s)"
            return _document(label, "\n".join(paragraphs), tuple(visuals))
    return Reading("Archive ZIP non prise en charge")


def protected_name(name: str) -> bool:
    name = name.casefold()
    return (
        name
        in {
            ".netrc",
            ".npmrc",
            ".pypirc",
            ".git-credentials",
            "credentials.json",
            "id_rsa",
            "id_ed25519",
            "id_ecdsa",
            "id_dsa",
        }
        or name.startswith(".env.")
        or name.endswith((".env", ".p8", ".p12", ".pfx", ".pem", ".key", ".jks", ".har"))
    )


# Un fichier de configuration peut contenir des secrets sous une extension quelconque.
_SECRET = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"
    r"|\bBearer\s+[a-z0-9._~+/-]{8,}"
    r"|\b(?:gh[pousr]_|github_pat_|sk-)[a-z0-9_-]{20,}"
    r"""|["']?(?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|private[_-]?key|password|authorization)["']?\s*[:=]\s*["']?[^\s"',}]{4,}""",
    re.IGNORECASE,
)


def read_file(path: Path, expected: Stamp) -> Reading:
    if protected_name(path.name):
        return Reading("Fichier potentiellement sensible, contenu non lu.")
    if path.name.casefold() == ".ds_store":
        return Reading("Métadonnées du Finder, contenu non lu.")
    if path.suffix.casefold() == ".dmg":
        return Reading("Image disque macOS, format non pris en charge.")
    if expected[3] > MAX_BYTES:
        return Reading("Fichier trop volumineux (> 24 Mio)")
    try:
        data = read_bytes(path, expected, MAX_BYTES)
    except OSError as exc:
        return Reading(f"Lecture impossible ({exc.strerror or type(exc).__name__})", error="access")
    except ValueError as exc:
        # L'empreinte a changé ou un contrôle de chemin a échoué.
        return Reading(str(exc), error="access")
    try:
        if not data:
            return Reading("Fichier vide, contenu indéterminé")
        if data.startswith(b"%PDF-"):
            return _pdf(data)
        if data.startswith((b"PK\x03\x04", b"PK\x05\x06")):
            return _office(data)
        fmt = image_format(data)
        if fmt:
            return Reading(f"Image {fmt}", visuals=(Visual(data),))
        if path.suffix.lower() in (".pdf", ".docx", ".odt", ".ods", ".odp"):
            return Reading("Document illisible, signature de format absente.", error="format")
        encoding = (
            "utf-16" if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) else "utf-8-sig"
        )
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            return Reading("Format binaire ou encodage non pris en charge")
        if any(ord(c) < 32 and c not in "\r\n\t\f" for c in text):
            return Reading("Format binaire non pris en charge")
        return _document("Texte", text)
    except UnsupportedImage as exc:
        return Reading(str(exc))
    except Exception as exc:
        # Certains parseurs incluent des octets privés dans leurs messages d'erreur.
        return Reading(f"Fichier illisible ({type(exc).__name__})", error="format")
