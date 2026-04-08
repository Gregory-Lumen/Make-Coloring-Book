"""Assemble prompts for coloring-book image generation."""

from __future__ import annotations

from parser import Character

COLORING_STYLE_SUFFIX = (
    "Black-and-white coloring book page with bold, clean outlines and closed shapes. "
    "No shading, no gradients, no color fills, no gray tones. "
    "Simple background. Large open areas suitable for coloring. "
    "Printable quality."
)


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


def build_character_ref_prompt(style: str, char: Character) -> str:
    """Prompt to generate a single character reference image."""
    return (
        f"Style: {style}. {COLORING_STYLE_SUFFIX}\n\n"
        f"Draw a single character standing alone on a plain white background, "
        f"facing forward, in a neutral pose.\n"
        f"Character: {char.name} — {char.description}.\n"
        f"Label the character with the text \"{char.name}\" written below."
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
