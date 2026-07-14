"""The fixed symbol catalog used by the birthday lock puzzle."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from collections.abc import Iterable


@dataclass(frozen=True, slots=True)
class SymbolSpec:
    """One stable, drawable symbol in the puzzle catalog."""

    id: str
    label: str
    icon_prompt: str


CATALOG: tuple[SymbolSpec, ...] = (
    SymbolSpec("heart", "Heart", "An unmistakable single heart with tasteful black-outline detail: a double or inner contour and a few small shine or decorative accent lines. No face, text, fill, grayscale, or clutter."),
    SymbolSpec("handshake", "Handshake", "Two childlike, kid-sized hands with rounded friendly proportions shaking in a clear, centered handshake. Avoid adult suit cuffs."),
    SymbolSpec("smiley_face", "Smiley Face", "A round smiling face with two dot eyes and a broad curved smile."),
    SymbolSpec("star", "Star", "A clear five-point star with a small number of simple surrounding sparkle marks for a magical feel, remaining a single uncluttered icon."),
    SymbolSpec("flower", "Flower", "A cheerful five-petal flower with a round center and a short stem."),
    SymbolSpec("cake", "Cake", "A small birthday cake with one tier, frosting, and a single candle."),
    SymbolSpec("balloon", "Balloon", "A round party balloon with a tied knot and a short dangling string."),
    SymbolSpec("party_hat", "Party Hat", "A cone-shaped striped party hat with a small pom-pom on top."),
    SymbolSpec("present_box", "Present Box", "A wrapped present box with a ribbon crossing its lid and a bow."),
    SymbolSpec("candle", "Candle", "A single upright candle with a small flame and a visible wick."),
    SymbolSpec("sun", "Sun", "A clean circular sun with clearly drawn rays and modest black-outline line detail. No eyes, mouth, smile, face, expression, or facial features."),
    SymbolSpec("rainbow", "Rainbow", "A clean arched rainbow with distinct bands and two small clouds."),
    SymbolSpec("ice_cream", "Ice Cream", "A single scoop of ice cream in a crisp cone with a waffle pattern."),
    SymbolSpec("popsicle", "Popsicle", "A rounded popsicle on a short stick with one simple bite-free shape."),
    SymbolSpec("watermelon_slice", "Watermelon Slice", "A triangular watermelon slice with a rind and several seeds."),
    SymbolSpec("cloud", "Cloud", "One unmistakable fluffy cloud with multiple rounded lobes and a few subtle interior black-outline contour or curl lines. No face, rain, sun, text, grayscale, or surrounding scene."),
    SymbolSpec("tree", "Tree", "A friendly leafy tree with a rounded canopy and a sturdy trunk."),
    SymbolSpec("butterfly", "Butterfly", "A symmetrical butterfly with four rounded wings and a thin body."),
    SymbolSpec("ladybug", "Ladybug", "A small ladybug with a round shell, center line, and visible spots."),
    SymbolSpec("bike", "Bike", "A simple bicycle icon with two wheels, a frame, handlebars, and a seat."),
    SymbolSpec("book", "Book", "An open book icon with two outlined pages and a clear center crease."),
    SymbolSpec("lego_piece", "Lego Piece", "Exactly one generic 2-by-4 interlocking toy brick with exactly eight visible round studs in two rows of four, shown from a clear angle. No logo or text; never 2-by-5."),
    SymbolSpec("unicorn", "Unicorn", "A friendly unicorn head with a single horn, mane, and gentle smile."),
    SymbolSpec("mermaid", "Mermaid", "A friendly mermaid with flowing hair and a clearly defined fish tail."),
    SymbolSpec("axolotl", "Axolotl", "A cute axolotl with a rounded body, four legs, and feathery external gills."),
    SymbolSpec("pencil", "Pencil", "A sharpened pencil with a pointed graphite tip, body, and eraser."),
    SymbolSpec("paper", "Paper", "A clearly recognizable single sheet of paper with one folded corner and a bold black-outline childlike sketch of a friendly dragon on the page. No text, grayscale, scenery, or extra objects."),
    SymbolSpec("rock", "Rock", "A smooth irregular rock with a few simple contour facets."),
    SymbolSpec("scissors", "Scissors", "A pair of open scissors with two blades, two finger loops, and a pivot."),
    SymbolSpec("gem", "Gem", "A faceted gemstone with a symmetric outline and several visible facets."),
)

CATALOG_IDS: tuple[str, ...] = tuple(item.id for item in CATALOG)
LEGACY_CATALOG_DIGEST = "6a2806a7dd83fa41f7bd1feef3b6f1a89fd66eae001155ab16a74dd08ea02914"


def catalog_digest(catalog: Iterable[SymbolSpec] = CATALOG) -> str:
    """Return the stable structural digest for a catalog's ordered symbol IDs."""

    symbol_ids = tuple(item.id for item in catalog)
    if symbol_ids == CATALOG_IDS:
        # Preserve v1 persisted puzzle and asset compatibility as prompts evolve.
        return LEGACY_CATALOG_DIGEST
    encoded = json.dumps(symbol_ids, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


CATALOG_DIGEST = catalog_digest()

# Names useful to callers that prefer the word "symbol" over "catalog".
SYMBOL_CATALOG = CATALOG
get_catalog_digest = catalog_digest
