import random
from io import BytesIO

from PIL import Image

from compositor import compose_reference_strip


def png(color: str) -> bytes:
    image = Image.new("RGBA", (10, 10), color)
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def test_reference_strip_default_preserves_randomized_compatibility(monkeypatch):
    monkeypatch.setattr(random, "shuffle", lambda names: names.reverse())

    output = compose_reference_strip(
        {"red": png("red"), "blue": png("blue")},
        ["red", "blue"],
    )

    with Image.open(BytesIO(output)) as sheet:
        assert sheet.getpixel((20, 20))[:3] == (0, 0, 255)


def test_reference_strip_can_be_explicitly_deterministic(monkeypatch):
    def fail_if_called(names):
        raise AssertionError("deterministic composition must not shuffle")

    monkeypatch.setattr(random, "shuffle", fail_if_called)

    output = compose_reference_strip(
        {"red": png("red"), "blue": png("blue")},
        ["red", "blue"],
        randomize=False,
    )

    with Image.open(BytesIO(output)) as sheet:
        assert sheet.getpixel((20, 20))[:3] == (255, 0, 0)
