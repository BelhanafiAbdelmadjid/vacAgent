import json
import os
from zipfile import ZipFile

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from vacagent.engine import Options, run
from vacagent.engine.extract import MAX_BYTES, MAX_CHARS, read_file
from vacagent.engine.model import Decision
from vacagent.engine.tools import inspect_entry


def test_binary_large_empty_unreadable_and_special_never_sent(root, settings, decide, monkeypatch):
    (root / "image.png").write_bytes(b"\x89PNG\x00\x02")
    (root / "empty").touch()
    (root / "bad.pdf").write_bytes(b"not pdf")
    (root / "bad.docx").write_bytes(b"not a zip")
    with (root / "big").open("wb") as stream:
        stream.truncate(MAX_BYTES + 1)
    os.mkfifo(root / "pipe")
    (root / "protected").write_text("secret")
    from vacagent.engine import extract

    original = extract.read_bytes

    def denied(path, *args):
        if path.name == "protected":
            raise PermissionError("test")
        return original(path, *args)

    monkeypatch.setattr(extract, "read_bytes", denied)
    calls = []
    state = run(
        Options(root, "clean", "auto", root_memory=False), settings, decide=decide({}, calls)
    )
    assert calls == []
    assert len(state["items"]) == 8
    assert not list((root / settings.review_dir).iterdir())
    html = state["report_path"].read_text()
    for message in [
        "binaire",
        "trop volumineux",
        "vide",
        "illisible",
        "PermissionError",
        "spécial",
    ]:
        assert message in html


def test_supported_readings_across_extensions(root):
    path = root / "anything.unknown"
    path.write_text("a" * (MAX_CHARS + 10))
    reading = read_file(path, inspect_entry(path)[1])
    assert reading.excerpt == "a" * (MAX_CHARS + 10) and "2 blocs" in reading.status
    path.write_bytes("Déclaration".encode("utf-16"))
    assert read_file(path, inspect_entry(path)[1]).excerpt == "Déclaration"
    for member in ("word/document.xml", "content.xml"):
        with ZipFile(path, "w") as archive:
            archive.writestr(member, '<doc xmlns:w="urn:test"><w:p><w:t>Facture</w:t></w:p></doc>')
        assert read_file(path, inspect_entry(path)[1]).excerpt == "Facture"


def test_pdf_text_and_image_only(root):
    path = root / "sample.pdf"
    writer = PdfWriter()
    page = writer.add_blank_page(220, 100)
    writer.write(path)
    assert "OCR" in read_file(path, inspect_entry(path)[1]).status
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )
    contents = DecodedStreamObject()
    contents.set_data(b"BT /F1 14 Tf 10 50 Td (Facture) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(contents)
    writer.write(path)
    reading = read_file(path, inspect_entry(path)[1])
    assert reading.excerpt == "Facture"


def test_report_tree_escapes_values_and_no_file_content(root, settings):
    nested = root / "Dossier & cours"
    nested.mkdir()
    source = nested / '<exemple "privé">.txt'
    source.write_text("DONNEE_PRIVEE_ABSENTE")

    def model(mode, ctx):
        return Decision(action="keep", reason="<script>alert(1)</script>", destination="", role="")

    state = run(Options(root, "organize", subdirs=True), settings, decide=model)
    html = state["report_path"].read_text()
    assert "<details open>" in html and "</summary>" in html
    assert html.index("Dossier &amp; cours") < html.index("&lt;exemple") < html.index("</details>")
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "Conserver" in html and "Sans validation" in html and "Sans modification" in html
    assert "DONNEE_PRIVEE_ABSENTE" not in html + state["log_path"].read_text() + repr(state)
    second = run(Options(root, "organize"), settings, decide=model)
    assert state["run_id"] != second["run_id"]
    assert state["report_path"].is_file() and second["report_path"].is_file()
    assert json.loads(state["log_path"].read_text().splitlines()[-1])["event"] == "end"


def test_protected_files_never_read_or_included_in_context(root, settings, decide, monkeypatch):
    from vacagent.engine import extract

    protected = (
        "AuthKey_DEMO.p8",
        "TEST.PEM",
        ".env.local",
        "development.env",
        ".git-credentials",
        ".pypirc",
        "credentials.json",
        "identite.p12",
        "id_ed25519",
        "export.har",
    )
    for name in (*protected, ".DS_Store", "install.dmg"):
        (root / name).write_text("NE_PAS_LIRE")
    (root / "config.json").write_text('{"client_secret": "VALUE_PRIVEE"}')
    (root / "note.md").write_text("Bearer VALUE_PRIVEE")
    label = "PRIVATE KEY"
    (root / "cle.txt").write_text(f"-----BEGIN {label}-----\nVALEUR")
    (root / "z.txt").write_text("note")
    allowed = {"config.json", "cle.txt", "note.md", "z.txt"}
    original = extract.read_bytes

    def controlled(path, *args):
        assert path.name in allowed
        return original(path, *args)

    checked = []

    def track(path, *args):
        checked.append(path.name)
        return controlled(path, *args)

    monkeypatch.setattr(extract, "read_bytes", track)
    calls = []
    state = run(Options(root, "organize", "auto"), settings, decide=decide({}, calls))
    assert len(calls) == 1 and calls[0]["name"] == "z.txt"
    assert set(checked) == allowed and not any(n in repr(calls) for n in protected)
    assert all(i.result == "skipped" for i in state["items"])
    stored = state["report_path"].read_text() + state["log_path"].read_text() + repr(calls)
    assert "VALUE_PRIVEE" not in stored and "NE_PAS_LIRE" not in stored
