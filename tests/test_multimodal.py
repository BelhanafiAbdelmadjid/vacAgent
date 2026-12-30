import base64
import io
import json
from dataclasses import replace
from zipfile import ZipFile

import httpx
import pytest
from PIL import Image, ImageDraw
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from vacagent.cli import main
from vacagent.engine import Options, run
from vacagent.engine.extract import MAX_CHARS, MAX_PAGES, MAX_TEXT, MAX_VISUALS, read_file
from vacagent.engine.model import LMStudio
from vacagent.engine.tools import inspect_entry
from vacagent.engine.vision import MAX_EDGE


def completion(**fields):
    content = json.dumps(fields)
    return httpx.Response(
        200, json={"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}
    )


def proposal(action="keep", destination="", certainty="clear"):
    return completion(
        action=action,
        destination=destination,
        certainty=certainty,
        role="",
        reason="Document de facturation.",
        nature="Facture de téléphone",
    )


def photo(fmt="PNG", size=(400, 200)):
    buf = io.BytesIO()
    image = Image.new("RGB", size, "white")
    ImageDraw.Draw(image).text((12, 12), "Facture de telephone", fill="black")
    image.save(buf, fmt)
    return buf.getvalue()


def scan():
    buf = io.BytesIO()
    image = Image.new("RGB", (200, 400), "red")
    image.paste("blue", (0, 200, 200, 400))
    image.save(buf, "PDF")
    return buf.getvalue()


def requests_for(root, settings, handle, **kwargs):
    calls = []

    def send(request):
        assert request.url.host == "127.0.0.1"
        assert request.url.path == "/v1/chat/completions"
        payload = json.loads(request.content)
        assert payload["response_format"]["type"] == "json_schema"
        calls.append(payload["model"])
        return handle(payload["model"], payload["messages"][1]["content"])

    with httpx.Client(transport=httpx.MockTransport(send)) as client:
        state = run(
            Options(root, "organize", "auto", **kwargs), settings, decide=LMStudio(settings, client)
        )
    return state, calls


def decoded(content):
    assert [part["type"] for part in content] == ["text", "image_url"]
    url = content[1]["image_url"]["url"]
    assert url.startswith("data:image/jpeg;base64,")
    return Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP", "HEIF"])
def test_visual_read_and_text_decision_are_separate(root, settings, fmt):
    settings = replace(settings, vision_model="test-vision")
    path = root / "nom-sans-indice.opaque"
    original = photo(fmt)
    path.write_bytes(original)

    def handle(model, content):
        if model == "test-vision":
            image = decoded(content)
            assert image.size == (400, 200)
            assert path.name not in repr(content)
            return completion(certainty="clear", summary="OBSERVATION_PRIVEE")
        context = json.loads(content)
        assert context["observations"] == [{"source": "Image 1", "summary": "OBSERVATION_PRIVEE"}]
        assert "data:image" not in content and context["name"] == path.name
        return proposal("move", "Factures")

    state, calls = requests_for(root, settings, handle)
    assert calls == ["test-vision", "test-text"]
    assert (root / "Factures" / path.name).read_bytes() == original
    assert "Facture de téléphone" in state["report_path"].read_text()
    stored = repr(state) + state["report_path"].read_text() + state["log_path"].read_text()
    assert "OBSERVATION_PRIVEE" not in stored and "data:image" not in stored


def test_exif_orientation_privacy_and_resize(root):
    path = root / "portrait.jpg"
    exif = Image.Exif()
    exif[274] = 6
    exif[270] = "CONFIDENTIEL"
    Image.new("RGB", (3000, 1500), "blue").save(path, exif=exif)
    reading = read_file(path, inspect_entry(path)[1])
    preview = reading.visuals[0].data_url()
    output = Image.open(io.BytesIO(base64.b64decode(preview.split(",")[1])))
    assert output.size == (MAX_EDGE // 2, MAX_EDGE)
    assert not output.getexif()
    assert Image.open(path).getexif()[270] == "CONFIDENTIEL"


def test_scanned_pdf_renders_full_page_and_rotation(root):
    path = root / "scans.pdf"
    writer = PdfWriter()
    page = PdfReader(io.BytesIO(scan())).pages[0]
    writer.add_page(page)
    writer.add_page(page).rotate(90)
    writer.write(path)
    reading = read_file(path, inspect_entry(path)[1])
    assert len(reading.visuals) == 2
    from vacagent.engine.render import render_page

    original = render_page(path.read_bytes(), 0, 1000)
    assert original.size == (500, 1000)
    assert original.getpixel((20, 20))[0] > 220 and original.getpixel((20, 20))[2] < 30
    assert original.getpixel((20, 960))[2] > 220 and original.getpixel((20, 960))[0] < 30
    rotated = render_page(path.read_bytes(), 1, 1000)
    assert rotated.size == (1000, 500)
    assert rotated.getpixel((20, 20))[0] < 30 and rotated.getpixel((960, 20))[2] < 30


def test_mixed_pdf_keeps_text_and_scans_beyond_third_page(root, settings):
    settings = replace(settings, vision_model="test-vision")
    path = root / "archive.pdf"
    writer = PdfWriter()
    for _ in range(3):
        writer.add_blank_page(220, 100)
    page = writer.add_blank_page(220, 100)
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
    contents.set_data(b"BT /F1 14 Tf 10 50 Td (Facture tardive) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(contents)
    writer.add_page(PdfReader(io.BytesIO(scan())).pages[0])
    writer.write(path)

    def handle(model, content):
        if model == "test-vision":
            assert decoded(content).size == (MAX_EDGE // 2, MAX_EDGE)
            return completion(summary="Reçu de paiement", certainty="clear")
        context = json.loads(content)
        assert "[Page 4]" in context["excerpt"] and "Facture tardive" in context["excerpt"]
        assert context["observations"] == [{"source": "Page 5", "summary": "Reçu de paiement"}]
        return proposal()

    state, calls = requests_for(root, settings, handle)
    assert calls == ["test-vision", "test-text"]
    assert "5 page(s)" in state["items"][0].analysis
    assert state["items"][0].action == "keep"


def test_long_text_no_silent_truncation(root, settings):
    path = root / "long.txt"
    original = "A" * MAX_CHARS + "B" * MAX_CHARS + "Ceci est la dernière ligne."
    path.write_text(original)
    blocks = []

    def handle(model, content):
        if len(blocks) < 3:
            blocks.append(content)
            return completion(summary=f"Bloc {len(blocks)}", certainty="clear")
        context = json.loads(content)
        assert context["excerpt"] == ""
        assert [o["block"] for o in context["observations"]] == [1, 2, 3]
        return proposal()

    state, calls = requests_for(root, settings, handle)
    assert len(calls) == 4 and "".join(blocks) == original
    assert "dernière ligne" not in state["log_path"].read_text()


@pytest.mark.parametrize(
    "stage", ["disabled", "uncertain", "blank", "invalid", "decision", "error"]
)
def test_fail_closed_even_in_auto(root, settings, stage):
    settings = replace(settings, vision_model="" if stage == "disabled" else "test-vision")
    path = root / "efface-moi.png"
    path.write_bytes(photo())

    def handle(model, content):
        if model == "test-vision":
            if stage == "error":
                return httpx.Response(404, text="PRIVE")
            if stage == "invalid":
                return completion(summary="PRIVE")
            return completion(summary="PRIVE", certainty="clear" if stage == "decision" else stage)
        return proposal("move", "Autres", "uncertain")

    state, calls = requests_for(root, settings, handle)
    assert list(root.iterdir()) == [path]
    assert len(calls) == (0 if stage == "disabled" else 2 if stage == "decision" else 1)
    item = state["items"][0]
    assert item.action == "skip"
    assert item.result == ("error" if stage in ("error", "invalid") else "skipped")
    assert "PRIVE" not in state["report_path"].read_text()


def test_failed_vision_model_does_not_block_independent_text(root, settings):
    settings = replace(settings, vision_model="test-vision")
    (root / "a.png").write_bytes(photo())
    (root / "b.txt").write_text("Bonjour")

    def handle(model, content):
        return httpx.Response(404) if model == "test-vision" else proposal()

    state, calls = requests_for(root, settings, handle)
    assert calls == ["test-vision", "test-text"]
    assert [i.action for i in state["items"]] == ["skip", "keep"]


@pytest.mark.parametrize("case", ["text", "pdf", "visuals", "animation"])
def test_reading_limits_skip_whole_file(root, settings, case):
    path = root / "file"
    if case == "text":
        path.write_text("x" * (MAX_TEXT + 1))
    elif case == "pdf":
        writer = PdfWriter()
        for _ in range(MAX_PAGES + 1):
            writer.add_blank_page(10, 10)
        writer.write(path)
    elif case == "visuals":
        with ZipFile(path, "w") as archive:
            archive.writestr("word/document.xml", "<doc><p>Intro</p></doc>")
            for i in range(MAX_VISUALS + 1):
                archive.writestr(f"word/media/{i}.png", photo())
    else:
        Image.new("RGB", (20, 20), "red").save(
            path, "GIF", save_all=True, append_images=[Image.new("RGB", (20, 20), "blue")]
        )
    state, calls = requests_for(root, settings, lambda *_: pytest.fail("Lecture partielle"))
    assert not calls and path.exists()
    assert state["items"][0].result == "skipped"


def test_cli_files_only_protects_unseen_children(root, settings, monkeypatch):
    folder = root / "lot"
    folder.mkdir()
    (folder / "a.txt").write_text("texte")
    (folder / "b.png").write_bytes(photo())
    monkeypatch.setenv("LM_STUDIO_MODEL", settings.model)
    monkeypatch.setenv("LM_STUDIO_VISION_MODEL", "vision-demo")
    monkeypatch.setenv("VACAGENT_RUNS_DIR", str(settings.runs_dir))
    monkeypatch.setenv("VACAGENT_CONF", str(settings.conf))
    calls = []

    def send(self, request, **kwargs):
        payload = json.loads(request.content)
        if payload["model"] == "vision-demo":
            response = completion(summary="Scan", certainty="clear")
        else:
            ctx = json.loads(payload["messages"][1]["content"])
            assert ctx["kind"] == "file"
            calls.append(ctx["name"])
            response = proposal()
        response.request = request
        return response

    monkeypatch.setattr(httpx.Client, "send", send)
    assert main(["organize", str(root), "--files-only", "--subdirs", "--execution", "auto"]) == 0
    assert calls == ["a.txt", "b.png"] and folder.exists()


def test_text_and_embedded_image_in_docx(root, settings):
    settings = replace(settings, vision_model="test-vision")
    path = root / "lettre.docx"
    with ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", "<doc><p>Voir le justificatif joint.</p></doc>")
        archive.writestr("word/media/image1.jpg", photo("JPEG"))

    def handle(model, content):
        if model == "test-vision":
            assert decoded(content).size == (400, 200)
            return completion(certainty="clear", summary="Justificatif de téléphone")
        context = json.loads(content)
        assert context["observations"][0]["summary"] == "Justificatif de téléphone"
        assert context["excerpt"] == "Voir le justificatif joint."
        return proposal()

    state, calls = requests_for(root, settings, handle)
    assert calls == ["test-vision", "test-text"] and state["items"][0].action == "keep"


def test_second_unclear_scan_blocks_entire_document(root, settings):
    settings = replace(settings, vision_model="test-vision")
    path = root / "archive.pdf"
    writer = PdfWriter()
    for _ in range(2):
        writer.add_page(PdfReader(io.BytesIO(scan())).pages[0])
    writer.write(path)
    confidence = iter(["clear", "uncertain"])

    def handle(model, content):
        assert model == "test-vision"
        return completion(certainty=next(confidence), summary="Brouillon")

    state, calls = requests_for(root, settings, handle)
    assert len(calls) == 2 and path.is_file()
    assert state["items"][0].result == "skipped"
    assert "Page 2" in state["items"][0].reason


def test_invalid_or_incomplete_vision_output_never_moves(root, settings, monkeypatch):
    settings = replace(settings, vision_model="vision")
    path = root / "test.pdf"
    path.write_bytes(scan())

    def fail(*args):
        raise ValueError("NE PAS JOURNALISER CET EXTRAIT")

    monkeypatch.setattr("vacagent.engine.vision.render_page", fail)
    state, calls = requests_for(
        root, settings, lambda *_: pytest.fail("Aucun appel pour un rendu défectueux")
    )
    assert not calls and path.exists()
    assert state["items"][0].result == "error"
    assert "NE PAS JOURNALISER" not in state["log_path"].read_text()


def test_balanced_text_chunks_and_unclear_block(root, settings):
    path = root / "document.txt"
    path.write_text("b" * (MAX_CHARS + 1))
    sizes = []

    def handle(model, content):
        sizes.append(len(content))
        return completion(certainty="clear" if len(sizes) == 1 else "uncertain", summary="Bloc")

    state, calls = requests_for(root, settings, handle)
    assert sizes == [MAX_CHARS // 2 + 1, MAX_CHARS // 2]
    assert len(calls) == 2 and path.is_file()
    assert state["items"][0].result == "skipped"


def test_misleading_extension_does_not_replace_content(root):
    path = root / "test.pdf"
    path.write_bytes(photo("PNG"))
    reading = read_file(path, inspect_entry(path)[1])
    assert reading.status == "Image PNG" and len(reading.visuals) == 1
