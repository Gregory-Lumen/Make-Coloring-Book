from PIL import Image

from main import compile_pdf, run_text_only


def test_compile_pdf_composites_transparent_black_pixels_onto_white(
    monkeypatch, tmp_path
):
    page = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
    page.putpixel((4, 4), (0, 0, 0, 255))
    page.save(tmp_path / "page-01.png", format="PNG")
    captured = {}

    def capture_save(image, path, **kwargs):
        captured["image"] = image.copy()

    monkeypatch.setattr(Image.Image, "save", capture_save)

    pdf_path = compile_pdf(tmp_path)

    assert pdf_path == tmp_path / f"{tmp_path.name}.pdf"
    assert captured["image"].getpixel((0, 0)) == (255, 255, 255)
    assert captured["image"].getpixel((4, 4)) == (0, 0, 0)


def test_compile_pdf_composites_transparent_black_la_pixels_onto_white(
    monkeypatch, tmp_path
):
    page = Image.new("LA", (8, 8), (0, 0))
    page.putpixel((4, 4), (0, 255))
    page.save(tmp_path / "page-01.png", format="PNG")
    captured = {}

    def capture_save(image, path, **kwargs):
        captured["image"] = image.copy()

    monkeypatch.setattr(Image.Image, "save", capture_save)

    compile_pdf(tmp_path)

    assert captured["image"].getpixel((0, 0)) == (255, 255, 255)


def test_cli_generation_keeps_opaque_background_as_its_compatibility_default(
    monkeypatch, tmp_path
):
    spec = tmp_path / "book.md"
    spec.write_text("## Style\nsimple\n## Pages\n### Page\na meadow\n")
    captured = {}

    class FakeImageClient:
        def __init__(self, **kwargs):
            captured.update(kwargs)

        def generate_image(self, prompt, size):
            return b"generated"

    monkeypatch.setattr("main.ImageClient", FakeImageClient)

    run_text_only(spec, tmp_path / "output")

    assert captured["background"] == "opaque"
