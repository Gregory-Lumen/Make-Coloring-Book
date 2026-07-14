from __future__ import annotations

import json
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from PIL import Image

from birthday_lock_puzzle.symbols import (
    NORMALIZATION_SIZE,
    SYMBOL_NAMES,
    generate_contact_sheet,
    generate_symbols,
    LazyImageGenerator,
    normalize_png,
    regenerate_symbol,
)


def fixture_png() -> bytes:
    image = Image.new("RGBA", (32, 32), (255, 255, 255, 0))
    for x in range(8, 24):
        for y in range(8, 24):
            image.putpixel((x, y), (0, 0, 0, 255))
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


class FakeGenerator:
    deployment = "fake-deployment"

    def __init__(self, failures: set[str] | None = None) -> None:
        self.calls: list[str] = []
        self.failures = failures or set()

    def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes:
        self.calls.append(prompt)
        symbol = next(name for name in SYMBOL_NAMES if name in prompt)
        if symbol in self.failures:
            raise RuntimeError(f"failed {symbol}")
        return fixture_png()


class SymbolsTests(unittest.TestCase):
    def test_normalization_is_one_bit_and_repeatable(self) -> None:
        first = normalize_png(fixture_png())
        second = normalize_png(fixture_png())
        self.assertEqual(first, second)
        with Image.open(BytesIO(first)) as image:
            self.assertEqual(image.size, NORMALIZATION_SIZE)
            self.assertEqual(image.mode, "1")

    def test_missing_assets_generate_once_and_manifest_has_checksums(self) -> None:
        with TemporaryDirectory() as directory:
            generator = FakeGenerator()
            assets = generate_symbols(
                Path(directory), generator, symbols=("heart", "lego_piece")
            )
            self.assertEqual(len(generator.calls), 2)
            self.assertIn("2x4", generator.calls[1])
            self.assertTrue(assets["heart"].normalized_path.exists())
            manifest = json.loads((Path(directory) / "manifest.json").read_text())
            self.assertEqual(manifest["assets"]["heart"]["state"], "complete")
            self.assertEqual(len(manifest["assets"]["heart"]["raw_sha256"]), 64)

    def test_raw_only_normalizes_without_generator(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "raw").mkdir()
            (root / "raw" / "heart.png").write_bytes(fixture_png())
            assets = generate_symbols(root, symbols=("heart",))
            self.assertTrue(assets["heart"].normalized_path.exists())

    def test_normalized_only_asset_reuses_with_manifest_record(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            generate_symbols(root, FakeGenerator(), symbols=("heart",))
            raw_path = root / "raw" / "heart.png"
            raw_path.unlink()
            manifest_path = root / "manifest.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["assets"]["heart"].pop("raw_file", None)
            manifest["assets"]["heart"].pop("raw_sha256", None)
            manifest_path.write_text(json.dumps(manifest))

            generator = FakeGenerator(failures={"heart"})
            assets = generate_symbols(
                root,
                generator,
                symbols=("heart",),
                deployment="fake-deployment",
            )
            self.assertTrue(assets["heart"].normalized_path.exists())
            self.assertEqual(generator.calls, [])

    def test_valid_assets_are_reused_and_later_failure_preserves_previous(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            first = FakeGenerator()
            generate_symbols(root, first, symbols=("heart",))
            generate_symbols(root, symbols=("heart",), deployment="fake-deployment")
            second = FakeGenerator(failures={"cake"})
            with self.assertRaises(RuntimeError):
                generate_symbols(root, second, symbols=("heart", "cake"))
            self.assertTrue((root / "normalized" / "heart.png").exists())

    def test_orphan_fails_before_replacing_it(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "normalized").mkdir()
            (root / "normalized" / "heart.png").write_bytes(fixture_png())
            with self.assertRaises(ValueError):
                generate_symbols(root, symbols=("heart",))
            self.assertTrue((root / "normalized" / "heart.png").exists())

    def test_regeneration_is_targeted(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            generator = FakeGenerator()
            generate_symbols(root, generator, symbols=("heart", "cake"))
            generator.calls.clear()
            regenerate_symbol(root, "heart", generator)
            self.assertEqual(len(generator.calls), 1)
            self.assertTrue((root / "normalized" / "cake.png").exists())

    def test_failed_regeneration_preserves_previous_asset(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            generate_symbols(root, FakeGenerator(), symbols=("heart",))
            normalized_path = root / "normalized" / "heart.png"
            previous = normalized_path.read_bytes()
            with self.assertRaises(RuntimeError):
                regenerate_symbol(root, "heart", FakeGenerator(failures={"heart"}))
            self.assertEqual(normalized_path.read_bytes(), previous)

    def test_manifest_version_mismatch_fails_loudly(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            generate_symbols(root, FakeGenerator(), symbols=("heart",))
            manifest_path = root / "manifest.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["manifest_version"] = "old"
            manifest_path.write_text(json.dumps(manifest))
            with self.assertRaises(ValueError):
                generate_symbols(root, symbols=("heart",))

    def test_contact_sheet(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            generate_symbols(root, FakeGenerator(), symbols=("heart", "cake"))
            sheet = generate_contact_sheet(root, symbols=("heart", "cake"), columns=2)
            with Image.open(sheet) as image:
                self.assertEqual(image.size, (512, 256))

    def test_lazy_default_client_receives_selected_deployment(self) -> None:
        client = Mock()
        client.generate_image.return_value = fixture_png()
        with patch("client.ImageClient", return_value=client) as image_client:
            generator = LazyImageGenerator(deployment="selected-deployment")
            generator.generate_image("heart")
            image_client.assert_called_once_with(deployment="selected-deployment")


if __name__ == "__main__":
    unittest.main()
