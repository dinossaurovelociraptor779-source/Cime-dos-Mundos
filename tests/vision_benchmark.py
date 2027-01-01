"""Benchmark de OCR com capas sintéticas. Não utiliza fotos de usuários."""
import json
import os
import tempfile
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image, ImageDraw, ImageFont, ImageFilter

with tempfile.TemporaryDirectory() as data_dir:
    os.environ["CIME_DATA_DIR"] = data_dir
    import server_legacy as legacy

    if not legacy.TESSERACT_AVAILABLE:
        raise RuntimeError("Tesseract precisa estar disponível para o benchmark.")
    font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    font = ImageFont.truetype(font_path, 38)
    small = ImageFont.truetype(font_path, 19)
    cases = [
        ("clean", "Aurora de Ferro", ["Aurora de Ferro"], 1, False),
        ("clean", "The Silver Orchard", ["The Silver Orchard"], 1, False),
        ("clean", "Violet Station", ["Violet Station"], 1, False),
        ("split", "Crown of Rain", ["Crown of", "Rain"], 1, False),
        ("split", "Amagami-san Chi no Enmusubi", ["Amagami-san Chi no", "Enmusubi"], 1, False),
        ("portrait", "Mission: Yozakura Family", ["Mission: Yozakura Family"], 1, True),
        ("small", "Orient", ["Orient"], 0.65, True),
        ("dim", "Platinum End", ["Platinum End"], 0.8, True),
        ("blur", "The Hidden Dungeon Only I Can Enter", ["The Hidden Dungeon", "Only I Can Enter"], 0.8, True),
        ("tilt", "Moonlit Harbor", ["Moonlit Harbor"], 0.8, False),
        ("inline", "Harbor of Glass", ["Harbor of Glass"], 1, False),
        ("metadata_first", "Winter Lantern", ["Winter Lantern"], 1, True),
        ("no_year", "The Quiet Planet", ["The Quiet Planet"], 1, False),
        ("three_lines", "Chronicles of the Silver Sky", ["Chronicles of", "the Silver", "Sky"], 1, True),
        ("ui_noise", "Echoes of Dawn", ["Echoes of Dawn"], 1, False),
        ("no_title", "", [], 1, True),
        ("no_title", "", [], 1, False),
    ]
    results = []
    for kind, expected, lines, scale, portrait in cases:
        size = (720, 1280) if portrait else (1280, 720)
        im = Image.new("RGB", size, "#101724")
        draw = ImageDraw.Draw(im)
        w, h = size
        for n in range(10):
            x = int((n * 137) % w)
            y = int((n * 73) % (h // 2))
            draw.ellipse((x, y, x + 110, y + 80), fill=(35+n*3, 55+n*2, 85+n*4))
        if lines:
            y = int(h * .55)
            draw.text((32, y-42), "Continuar", font=small, fill="#eeeeee")
            if kind == "metadata_first":
                draw.text((32, y), "Fantasia, Aventura • 2024", font=small, fill="#bfc7d4")
                y += 35
            for line in lines:
                label = line + " • 2024" if kind == "inline" else line
                draw.text((32, y), label, font=font, fill="#bdbdbd" if kind == "dim" else "white")
                y += 47
            if kind == "ui_noise":
                draw.text((32, y), "Continuar", font=small, fill="#eeeeee")
                y += 27
            if kind not in ("inline", "metadata_first"):
                meta = "Fantasia, Aventura" if kind == "no_year" else "Fantasia, Aventura • 2024"
                draw.text((32, y+5), meta, font=small, fill="#bfc7d4")
            draw.text((32, y+40), "Comentarios    Curtir    Favoritado", font=small, fill="#bfc7d4")
        if kind == "tilt":
            im = im.rotate(2, fillcolor="#101724")
        if kind == "blur":
            im = im.filter(ImageFilter.GaussianBlur(1.1))
        if scale != 1:
            im = im.resize((int(w*scale), int(h*scale)), Image.Resampling.LANCZOS)
        import io
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        text = legacy.read_image_anchor_text(buf.getvalue())
        results.append({"kind": kind, "expected": expected, "lines": text.splitlines()})
    Path("vision-benchmark.json").write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
    print("OCR sintético concluído:", len(results), "casos")
