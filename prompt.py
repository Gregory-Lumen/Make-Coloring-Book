"""Assemble prompts for coloring-book image generation."""

from __future__ import annotations

from character_library import CharacterRecord
from parser import Character
from prompt_resolver import ResolvedPrompt

COLORING_STYLE_SUFFIX = (
    "Black-and-white coloring book artwork with bold, clean outlines and closed shapes. "
    "Use useful interior line art, but no shading, gradients, color fills, or gray tones. "
    "Keep the composition isolated on a plain white or transparent background with no text "
    "or background clutter. Use one unified practical outer outline around the complete "
    "composition, with a bold external contour and large open areas suitable for coloring. "
    "Printable quality."
)


class PromptAssemblyError(ValueError):
    """Raised when a resolved artwork prompt is missing required identity data."""


def _character_anchor(char: Character) -> str:
    return f"{char.name}: {char.description}"


def build_page_prompt(
    style: str,
    characters: list[Character],
    scene: str,
    mode: str = "text-only",
) -> str:
    """Build the full prompt for a single page.

    In text-only mode the character descriptions are inlined.
    In reference mode we just name them and tell the model to
    match the attached reference sheet.
    """
    parts: list[str] = []

    parts.append(f"Style: {style}. {COLORING_STYLE_SUFFIX}")

    if mode == "text-only":
        anchor_block = "\n".join(_character_anchor(c) for c in characters)
        parts.append(f"Characters in this scene:\n{anchor_block}")
    else:
        names = ", ".join(c.name for c in characters)
        parts.append(
            f"Characters in this scene: {names}. "
            "Match each character's appearance exactly to the attached reference sheet."
        )

    # Replace [CharName] tokens with just the name for readability
    clean_scene = scene
    for c in characters:
        clean_scene = clean_scene.replace(f"[{c.name}]", c.name)
    parts.append(f"Scene: {clean_scene}")

    return "\n\n".join(parts)


def build_artwork_prompt(
    style: str,
    resolved_prompt: ResolvedPrompt,
    characters: tuple[CharacterRecord, ...] | None = None,
) -> str:
    """Build one isolated composition request from a resolved scene.

    The resolved scene is kept intact, while each character is listed in first-seen
    order with both its canonical library name and enriched identity description.
    """
    selected = tuple(characters) if characters is not None else resolved_prompt.characters
    if tuple(record.id for record in selected) != tuple(
        record.id for record in resolved_prompt.characters
    ):
        raise PromptAssemblyError(
            "Artwork characters must match the resolved prompt in first-seen order"
        )

    identity_lines: list[str] = []
    for record in selected:
        enriched = record.enriched_description
        if not isinstance(enriched, str) or not enriched.strip():
            raise PromptAssemblyError(
                f"Character '{record.name}' is missing its enriched identity description"
            )
        identity_lines.append(
            f"- {record.name} (canonical reference: {record.name}): {enriched.strip()}"
        )

    identity_block = "\n".join(identity_lines) or "- No library characters are present."
    style_text = style.strip() if isinstance(style, str) else ""
    return (
        f"Style: {style_text}. {COLORING_STYLE_SUFFIX}\n\n"
        "Composition requirements: create exactly one isolated black-and-white "
        "composition for the scene below. Preserve the user's scene, actions, relative "
        "relationships, and every listed character. The canonical references are identity "
        "anchors, not separate panels or extra subjects. Make all subjects recognizable, "
        "connected by one practical enclosing outline, and keep the outer contour bold "
        "and unbroken. Do not add words, labels, borders, scenery, frames, or decorative "
        "background clutter.\n\n"
        f"Resolved scene:\n{resolved_prompt.text}\n\n"
        f"Enriched character identities:\n{identity_block}"
    )


build_composition_prompt = build_artwork_prompt


def build_character_ref_prompt(style: str, char: Character) -> str:
    """Prompt to generate a single character reference image."""
    return (
        f"Style: {style}. {COLORING_STYLE_SUFFIX}\n\n"
        "Draw a single character standing alone on a plain white or transparent "
        "background when supported, facing forward, in a neutral pose. Keep the "
        "character isolated with no scenery or text.\n"
        f"Character: {char.name} — {char.description}."
    )


DESCRIBE_CHARACTER_PROMPT = (
    "You are helping create a coloring book with consistent characters. "
    "Describe this character in precise visual detail so that an artist "
    "could recreate them consistently across many different scenes and poses. "
    "Focus on: body shape and proportions, facial features, hair/mane/fur, "
    "clothing and accessories, any distinguishing marks or patterns. "
    "Be specific about shapes, sizes, and relative proportions. "
    "Output ONLY the description as a single dense paragraph, no preamble."
)
