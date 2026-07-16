# make-coloring-page

Generate coloring books from a simple markdown spec using Azure AI Foundry image models.

## Prerequisites

- Python 3.13+
- [UV](https://docs.astral.sh/uv/) package manager
- Azure CLI logged in (`az login`) — the tool uses `DefaultAzureCredential`
- Two Azure AI Foundry deployments:
  - **gpt-image-1.5** (or gpt-image-1) for image generation
  - **gpt-4o** (or any vision-capable chat model) for the enriched description step

## Setup

```bash
git clone <this-repo>
cd make-coloring-page
cp .env.example .env   # edit with your Azure endpoints
uv sync
```

Edit `.env` with your Azure AI Foundry endpoints and deployment names.

## Writing a Coloring Book Spec

Create a markdown file with three sections:

```markdown
## Style

Simple, cute, black-and-white line drawings with no shading

## Characters

Dragon: "chubby, friendly, two horns, likes to smile"
Princess: "poofy dress, crown, wavy shoulder-length hair"

## Pages

### Page

[Dragon] and [Princess] having a tea party.

### Page (landscape)

[Dragon] flying over a castle while [Princess] waves from a tower.

### Page

[Princess] reading a book under a tree.
```

**Style** — A shared prompt fragment applied to every page.

**Characters** — `Name: "description"` pairs. These are referenced in pages with `[Name]`.

**Pages** — Each `### Page` heading starts a new page. Add `(landscape)` or `(square)` in
parentheses for non-portrait orientations (default is portrait / 1024×1536).
Page numbers are auto-assigned; you don't need to number them. A character can be
referenced multiple times in the same scene — the description is only inserted once.

## Usage

```bash
# Generate with enriched mode (default — best quality + consistency)
uv run python main.py my-coloring-book.md

# Specify output directory
uv run python main.py my-coloring-book.md --output-dir my-output

# Skip PDF compilation
uv run python main.py my-coloring-book.md --no-pdf

# Use a simpler mode (faster, less consistent characters)
uv run python main.py my-coloring-book.md --mode text-only
```

## Generation Modes

| Mode | Description | API Calls |
|------|-------------|-----------|
| `enriched` (default) | Generates character reference images, extracts detailed descriptions via GPT-4o vision, then generates pages with rich identity anchors. Best balance of consistency and dynamic poses. | refs + vision + pages |
| `text-only` | Uses only the brief character descriptions from the spec. Fastest, but least consistent across pages. | pages only |
| `reference` | Sends a composite character reference sheet alongside each page prompt via the image edits API. Most consistent, but produces static poses. | refs + pages |

## Incremental Regeneration

The tool tracks what has been generated via a `.manifest.json` and content-addressed
`.cache/` directory in the output folder. On re-runs:

- **Page text changed** → only that page regenerates
- **Character description changed** → that character's reference + enriched description + all pages featuring them regenerate
- **Pages reordered/inserted/deleted** → only genuinely new pages generate; existing pages are reused from cache regardless of position
- **Nothing changed** → instant no-op

## Output

```
my-coloring-book/
  page-01.png            # coloring pages
  page-02.png
  ...
  my-coloring-book.pdf   # compiled PDF (all pages, portrait orientation)
  refs/                  # character reference images (enriched/reference mode)
    Dragon.png
    Princess.png
    enriched_descriptions.json
  .cache/                # content-addressed page cache
  .manifest.json         # change-tracking manifest
```

## Project Structure

```
main.py         CLI entry point and orchestration
parser.py       Markdown spec → ColoringBook dataclass
client.py       Azure OpenAI API client (image generation, editing, vision)
prompt.py       Prompt assembly with coloring-book style engineering
compositor.py   Pillow compositing for reference image strips
```

## Birthday lock puzzle

The separate `birthday-lock-puzzle` command creates deterministic birthday
printouts and can use local fixture images without contacting Azure:

```bash
uv run birthday-lock-puzzle generate-symbols --offline
uv run birthday-lock-puzzle generate-puzzle --overwrite
uv run birthday-lock-puzzle make-contact-sheet
uv run birthday-lock-puzzle verify
uv run birthday-lock-puzzle build-pdfs
```

Artifacts default to `output/birthday-lock-puzzle/`. Use `--fixture-dir` with
`generate-symbols` for supplied PNG/JPEG assets, and pass `--overwrite` only
when replacing existing artifacts. `build-pdfs` validates the saved
`puzzle.json`, manifest, and symbol images; it never regenerates puzzle data.
Contact sheets use the same manifest checksum validation and place each stable
catalog label below its icon for review and targeted regeneration.
The canonical puzzle has 30 locks, uses every symbol three times, and never
repeats an unordered symbol pair, yielding 90 distinct pairs.

Lock tags are 3x6 inches with a punch guide centered 0.75 inches from the top.
Handout cards are 3x2 inches with a punch guide centered 0.5 inches from the
top, a large symbol area, and a separate large setup digit.

Approved normalized symbol PNGs are stored in
`birthday_lock_puzzle/assets/symbols/`. The canonical puzzle and symbol
manifest are stored in `birthday_lock_puzzle/data/`; raw generation files,
contact sheets, PDFs, and intermediates stay under the ignored output folder.
Use `--offline` only for deterministic local fixture runs.

## Friendship Dance

The gated `friendship-dance-puzzle` pipeline is offline-first and keeps each
generation, review, and publication step explicit:

```bash
uv run friendship-dance-puzzle generate-canonicals --offline
uv run friendship-dance-puzzle make-canonical-sheet
uv run friendship-dance-puzzle approve-canonicals --reviewer YOUR_NAME
uv run friendship-dance-puzzle generate-occurrences --offline
uv run friendship-dance-puzzle make-occurrence-sheet
uv run friendship-dance-puzzle approve-occurrences --reviewer YOUR_NAME
uv run friendship-dance-puzzle generate-geometry
uv run friendship-dance-puzzle compose-poster
uv run friendship-dance-puzzle approve-poster --reviewer YOUR_NAME
uv run friendship-dance-puzzle make-overlay-review
uv run friendship-dance-puzzle approve-overlay --reviewer YOUR_NAME
uv run friendship-dance-puzzle build-pdf
uv run friendship-dance-puzzle verify
```

Artifacts default to `output/friendship-dance-puzzle/`. Existing artifacts,
manifests, and approvals are verified rather than silently replaced. Add
`--online` to an explicit generation command to use Azure after a cache miss;
fixture mode remains the default.

The physical master is a portrait 5-by-6 jigsaw layout. Its 3-by-5 portrait
poster preview uses only the title and numbered move captions; approved
occurrence images remain the direct source artwork for future portrait-A4
piece pages.

For each provider response, the pipeline retains the exact source PNG under
`images/raw/candidates/` or `images/raw/occurrences/` and records its
content-addressed path and SHA-256 in `images/manifest.json` before
normalizing it. These local forensic originals remain in the ignored output
directory; only normalized images are included in a staged release.
