"""Essai explicite avec LM Studio. À lancer séparément de la suite hors ligne."""

import json
from dataclasses import replace

from PIL import Image, ImageDraw, ImageFont

from vacagent.engine import Options, Settings, run


def test_facture_sans_indice_dans_le_nom(tmp_path):
    base = tmp_path.resolve()
    root = base / "essai"
    root.mkdir()
    target = base / "Factures"
    target.mkdir()
    conf = base / "conf.json"
    conf.write_text(json.dumps({str(target): "Factures de téléphone et d'accès internet."}))
    settings = replace(Settings.load(), conf=conf, runs_dir=base / "runs")
    assert settings.vision_model, "Renseigner LM_STUDIO_VISION_MODEL dans le fichier .env."
    path = root / "img_042.png"
    image = Image.new("RGB", (1050, 620), "white")
    draw = ImageDraw.Draw(image)
    draw.multiline_text(
        (55, 60),
        "FACTURE TELEPHONE\n\nAbonnement mobile - janvier 2026\nTotal TTC  24 EUR\nFacture acquittee",
        font=ImageFont.load_default(size=46),
        fill="black",
        spacing=22,
    )
    image.save(path)
    state = run(
        Options(root, "clean", files_only=True, root_memory=False),
        settings,
        approve=lambda _: False,
    )
    item = next(i for i in state["items"] if i.path == path)
    assert path.is_file() and not list(target.iterdir())
    assert item.destination == target / path.name and item.validation == "rejected", (
        item.analysis,
        item.reason,
        item.detail,
    )
