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
`IMAGE_OUTPUT_FORMAT=png` and `IMAGE_BACKGROUND=transparent` are explicit
ChompSaw settings. The inherited CLI explicitly requests an opaque generation
background so its existing output remains unchanged. Azure errors are surfaced
rather than silently switching providers or parameters.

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

## Local Web App

Run the local ChompSaw Pattern Generator shell:

```bash
uv run chompsaw-web
```

Open <http://127.0.0.1:8000> in a browser. The service health check is available
at <http://127.0.0.1:8000/health>.

The web app starts generation as a bounded, application-scoped background job:
the project page returns immediately, reports queued/running stages, and shows
the generated artwork preview before contouring and export finish. The local
workflow creates a Keychain or Standee project, enters a scene, resolves
optional library references, generates artwork, inspects the measured template,
and downloads its PDF. Projects are stored as
inspectable files under `PROJECT_STORE_ROOT` (or
`~/.make-coloring-book/projects`). Each project publishes an atomic
`active.json` pointer to an immutable generation directory; candidate inputs
and all derived files become active together, so a failed Azure request does
not replace a prior result. Only one generation may run per project; queued
work is cancelled during server shutdown while an in-flight provider call is
allowed to finish. Interrupted owned staging generations are boundedly
recovered; unmarked leftovers are reported rather than guessed away.
Legacy pre-pointer directories are reported as an explicit schema error and
are never silently discarded.
Reopen a saved project from the dashboard. Regeneration uses the saved prompt
and settings; **Rebuild contour only** reads the saved artwork and makes no
Azure call.

Project and character stores use the `secure_storage` component rather than
check-then-open pathname validation. On Windows, every guarded directory
handle requests `FILE_SHARE_READ` only: it does not share write or delete
access. All components of an absolute child pathname remain guarded for the
whole operation, and child file I/O uses verified no-follow handles. Windows
therefore avoids directory renames while those guards are held: it writes
directly to guarded child files and publishes append-only pointer records.
POSIX uses directory descriptors with `O_NOFOLLOW` and opens a fresh
descriptor for each enumeration instead of sharing the retained directory
offset. Only stable root/component anchors live for the store lifetime;
project, character, generation, and staging guards are operation-scoped and
close with their context managers, including partially opened nested paths.
Stores expose `close()` and context-manager lifecycles for deterministic handle
cleanup.

Writer operations acquire crash-releasing locks in the root `.locks` directory:
project commits use one project lock and character writes use both the library
selection lock and the deterministic character-slug lock. POSIX locks use
`flock` on no-follow lock files; Windows opens no-follow lock handles with
`FILE_SHARE_NONE`. Lock filenames are never used as liveness markers, so a
process crash cannot poison a future operation. Every staging/final path also
has an operation-owner marker. Recovery runs under the matching lock and only
removes marker-owned, unreferenced artifacts; it preserves the active
generation and complete character records. Unmarked or malformed state is
reported rather than guessed away. Recovery is intentionally bounded to the
known staging/slug/generation name patterns.

`active.json` is an append-only newline-delimited pointer log. Readers scan
backward and accept only complete, schema-valid records whose generation state
and referenced assets are readable. A torn, malformed, missing-generation, or
corrupt suffix is skipped in favor of the newest valid prior record. On POSIX,
directory descriptors are fsynced after creation, file creation, replacement,
and generation rename; pointer file data and its containing directory are
fsynced after publication. Windows uses the corresponding flushed file
handles and share-denied directory anchors.

If Azure settings live in an authorized env file outside this checkout, load
that file explicitly without copying or printing it:

```bash
uv run chompsaw-web --env-file "C:\Users\gregorylumen\src\experiments\make-coloring-page\.env"
```

`MAKE_COLORING_BOOK_ENV_FILE` is an equivalent environment setting. Normal
`.env` loading remains supported. The app never stores tokens in project
directories and does not display configuration values.

The web app also provides a local character library at
<http://127.0.0.1:8000/characters>. Create reusable characters with an original
description, or import an existing output folder containing
`refs/<Name>.png` and (optionally) `refs/enriched_descriptions.json`. The
library is stored under `CHARACTER_LIBRARY_ROOT` when set, otherwise under
`~/.make-coloring-book/characters`; it is plain files and can be copied between
machines.

Creating or importing a character immediately materializes its reusable identity:
the web app generates a transparent PNG reference when needed and asks the vision
model for the enriched visual description. The character page labels each record
`Ready`, `Missing reference`, or `Missing enriched description`; incomplete records
can be repaired with **Generate identity**. A provider failure leaves the original
record (or any successfully cached reference) retryable and reports the character
and safe cause instead of marking it ready.

Freeform project prompts reference library records explicitly with bracket
tokens such as `[Unicorn-Pegasus] and [Fairy] playing soccer`. Tokens are
case-insensitive and punctuation/spacing tolerant. Repeated references are
deduplicated in first-seen order; unknown or ambiguous names are reported
instead of guessed.

Resolved artwork requests preserve the complete scene and include every resolved
character's canonical reference PNG and enriched identity description. Multiple
references are composed in first-seen order into one deterministic labeled PNG
sheet for Azure's single-image edit endpoint.

Generated artwork can be previewed and contoured through
`POST /api/contour-preview` with a PNG upload. Contour isolation is explicit:
`alpha` uses RGBA alpha, while `opaque-white` flood-fills an opaque white
background. The response contains a normalized closed path and preview mask;
simplification and padding are normalized image fractions.

### Physical validation

Print the PDF at **Actual Size / 100%** (disable “Fit to page”). Measure the
20 mm calibration mark before cutting. Punch the keychain hole and cut the
outline. For standees, cut the flat-bottom body and both strips for each
triangular stand. Insert both strips into the body, then join their complementary
rear slots; tune fit allowance if a joint is too tight or loose. Physical fit is user-validated:
cardboard, cutters, printers, and finishing tolerances vary.

## Measured cut geometry

The public `geometry`, `layout`, and `vector_export` modules turn a
`ContourResult` plus RGBA artwork into measured cut pieces without changing
the requested artwork dimensions:

```python
from geometry import KeychainRequest, build_keychain
from layout import layout_keychain
from vector_export import export_pdf

keychain = build_keychain(contour, KeychainRequest(50, 50))  # artwork millimetres
pdf_bytes = export_pdf(layout_keychain(keychain), artwork_bytes=artwork_png)
```

Keychain width and height are the exact **artwork/body** dimensions and are
limited to 76.2 mm each. The finished cut envelope is the single
`keychain_finished_dimensions()` result: it adds a connected rounded punch tab
above the body and centers the tab over the final width. Existing projects
keep their saved numeric values under these artwork-size semantics. Hole
diameters are limited to 20 mm and safe web to 10 mm so the nominal finished
envelope remains printable on A4. Standees use 3 mm cardboard, a 1 mm fit
allowance, 35 mm rear depth, 10 mm forward projection, and 20 mm-tall strips by
default. Each triangular stand uses two angle-compensated half-lap strips.
Bodies wider than 100 mm automatically use two fixed-size stands, with an
explicit one/two-stand override. PDF pages are exact A4, preserve 1:1
dimensions, and include vector cut lines, labels, a print-at-100%-percent
instruction, and a 20 mm calibration mark. Artwork is clipped to the original
body silhouette; source images are cropped to those same subject coordinates
before placement. Standee cut lines use a separate outward envelope that rounds
fine silhouette detail and narrow concavities while preserving the balanced
flat base. The tab and punch hole remain blank.

Standee width and height size the cropped artwork subject before cut geometry
is generated. Unlocked dimensions may stretch the artwork independently in
each axis. New standee projects default to a locked source aspect ratio:
editing either dimension derives the other from the isolated subject's pixel
ratio. Existing projects remain unlocked until requested. The cut body then
adds a configurable artwork-to-border margin (7 mm by default) and the flat
stand base; these additions do not rescale the artwork.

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
character_library.py  Filesystem-backed reusable character records
character_library_types.py  Character records and library errors
character_identity.py  Lazy reference generation and vision enrichment
character_library_identity.py  Atomic completion updates for stored identities
character_library_recovery.py  Bounded owned-record recovery
prompt_resolver.py    Freeform bracket-token resolution
compositor.py   Pillow compositing for reference image strips
artwork.py      Azure artwork requests/results and reference-sheet orchestration
project_store.py Filesystem project state and atomic derived-asset commits
project_store_recovery.py Bounded owned-generation recovery
secure_storage.py Handle-anchored, no-follow storage contract and backends
secure_storage_locks.py Crash-releasing POSIX/Windows interprocess locks
storage_ownership.py Operation ownership markers for crash recovery
web/app.py       Thin server-rendered HTTP boundary for projects and previews
web/generation_jobs.py  Public bounded worker-pool manager
web/generation_job_lifecycle.py  Admission, reservations, and worker lifecycle
web/generation_job_state.py  Thread-safe job snapshots, events, and preview bounds
web/generation_routes.py  Generation admission, status, and transient preview routes
web/character_routes.py  Character creation, import, status, and repair routes
web/dependencies.py  Lazy production and test dependency wiring
web/workflow.py  Synchronous workflow API with optional progress callbacks
web/workflow_steps.py  Identity, artwork, contour, geometry, and export stages
web/standee_sizing.py  Aspect-ratio-locked standee dimension derivation
generation_progress.py  Domain-neutral stages and progress events
web/forms.py     Consistent project form validation
contour.py      Deterministic alpha/opaque-white external contour extraction
contour_geometry.py  Small deterministic polygon simplification helpers
geometry.py       Measured keychain and public geometry API
keychain_limits.py Shared physical and printable keychain limits
keychain_dimensions.py Nominal keychain envelope and value validation
keychain_domain.py Validated keychain requests and geometry data
keychain_builder.py Centered keychain construction
keychain_geometry.py Raster-union helper for connected keychain tabs
standee_domain.py    Standee requests and measured geometry records
standee_geometry.py  Balanced two-strip triangular stand construction
standee_envelope.py  Gentle child-cuttable outer contour construction
standee_base.py      Blended flat-base contour construction and validation
artwork_crop.py      Shared subject-bound artwork cropping
layout.py         Exact-size A4 piece placement
vector_export.py  Self-contained SVG/PDF export and previews
svg_preview.py    Bounded fallback SVG preview rasterizer
vector_export_errors.py Shared vector export error types
export.py         Public export aliases
```
