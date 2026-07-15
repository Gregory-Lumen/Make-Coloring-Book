from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from importlib.resources import files
import json
from pathlib import Path
import subprocess

import pytest
from PIL import Image, ImageDraw

from friendship_dance_puzzle.approvals import (
    ApprovalStage,
    create_approval,
    deserialize_approval,
    serialize_approval,
    verify_approval,
)
from friendship_dance_puzzle.artifact_io import (
    ArtifactFormatError,
    IntegrityError,
    StaleArtifactError,
    load_current_release,
    publish_release,
)
from friendship_dance_puzzle.content_validation import validate_content
from friendship_dance_puzzle.geometry import generate_geometry, reverse_edge
from friendship_dance_puzzle.geometry import piece_bounds
from friendship_dance_puzzle.geometry import (
    MIN_CONTIGUOUS_OVERLAP_MM,
    NORMAL_MISMATCH_MM,
)
from friendship_dance_puzzle.geometry_validation import (
    sample_edge,
    validate_geometry,
    wrong_fit_report,
)
from friendship_dance_puzzle.dimensions import (
    PIECE_AREA_HEIGHT_MM,
    PIECE_AREA_WIDTH_MM,
)
from friendship_dance_puzzle.image_backend import FixtureDanceBackend
from friendship_dance_puzzle.images import (
    CacheCorruptionError,
    build_pose_prompt,
    generate_dance_images,
    normalize_png,
)
from friendship_dance_puzzle.poster import (
    compose_poster,
    fixture_occurrence_assets,
    render_preview_png,
)
from friendship_dance_puzzle.render_pdf import build_pdf
from friendship_dance_puzzle.render_preview import make_overlay_review
from friendship_dance_puzzle.spec import (
    DanceMove,
    HOORAY,
    MOVE_ORDER,
    build_spec,
    move_label,
    serialize_spec,
    validate_spec,
)
from friendship_dance_puzzle.verify import verify_pdf


def test_spec_has_exact_order_and_accessibility_contracts() -> None:
    spec = build_spec()
    validate_spec(spec)

    assert HOORAY == "Hooray"
    assert tuple(item.move for item in spec.occurrences) == MOVE_ORDER
    assert tuple(move_label(move) for move in MOVE_ORDER)[5] == "Hooray"
    assert len({item.metadata.profile_ids[0] for item in spec.occurrences}) == 15
    wheelchair = next(item for item in spec.profiles if item.wheelchair)
    hearing_aid = next(item for item in spec.profiles if item.hearing_aid)
    assert wheelchair.profile_id in spec.occurrences[2].metadata.profile_ids
    assert spec.occurrences[2].move is DanceMove.STRONG
    assert hearing_aid.profile_id in spec.occurrences[1].metadata.profile_ids
    assert "subject-right" in spec.poses[5].arm_action
    assert "subject-right" in spec.poses[6].arm_action
    packaged = json.loads(
        files("friendship_dance_puzzle").joinpath("data", "spec.json").read_text()
    )
    assert packaged == json.loads(serialize_spec(spec))


def test_frog_prompt_requires_one_human_child_without_animal_figures() -> None:
    frog = next(pose for pose in build_spec().poses if pose.move is DanceMove.FROG)
    prompt = build_pose_prompt(frog)

    assert frog.body_action == "child in a deep frog-like crouch"
    assert frog.exclusions == (
        "no hands on the floor",
        "no frog, animal, mascot, toy, prop, costume, or second figure",
    )
    assert "Exactly one generic stylized human child in a deep frog-like crouch." in prompt
    assert "Never draw a frog, animal, mascot, toy, prop, costume, or second figure." in prompt
    assert frog.lower_body_action in prompt
    assert "pure black and white" in prompt


def test_normalization_is_mode_one_and_deterministic() -> None:
    source = Image.new("RGBA", (1024, 1536), (255, 255, 255, 0))
    draw = ImageDraw.Draw(source)
    draw.ellipse((300, 200, 700, 600), fill=(0, 0, 0, 255))
    stream = BytesIO()
    source.save(stream, format="PNG")

    first = normalize_png(stream.getvalue())
    second = normalize_png(stream.getvalue())
    assert first == second
    with Image.open(BytesIO(first)) as image:
        assert image.size == (1024, 1536)
        assert image.mode == "1"


def test_image_generation_resumes_and_detects_corruption(tmp_path: Path) -> None:
    class CountingBackend(FixtureDanceBackend):
        def __init__(self) -> None:
            self.generated = 0
            self.edited = 0
            self.provider_outputs: list[bytes] = []

        @staticmethod
        def source_bytes(data: bytes) -> bytes:
            with Image.open(BytesIO(data)) as source:
                image = source.convert("RGBA")
            image.putpixel((0, 0), (200, 200, 200, 255))
            stream = BytesIO()
            image.save(stream, format="PNG")
            return stream.getvalue()

        def generate_image(self, prompt: str, size: str = "1024x1536") -> bytes:
            self.generated += 1
            source = self.source_bytes(super().generate_image(prompt, size))
            self.provider_outputs.append(source)
            return source

        def edit_image(self, reference_png: bytes, prompt: str,
                       size: str = "1024x1536") -> bytes:
            self.edited += 1
            source = self.source_bytes(super().edit_image(reference_png, prompt, size))
            self.provider_outputs.append(source)
            return source

    backend = CountingBackend()
    first = generate_dance_images(tmp_path, backend)
    assert (backend.generated, backend.edited) == (9, 15)
    cache = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    for records, normalized_folder, raw_folder, expected_count in (
        (cache["candidates"], "candidates", "candidates", 9),
        (cache["occurrences"], "occurrences", "occurrences", 15),
    ):
        assert len(records) == expected_count
        for record in records.values():
            raw = (tmp_path / "raw" / raw_folder / record["raw_path"]).read_bytes()
            normalized = (tmp_path / normalized_folder / record["path"]).read_bytes()
            assert sha256(raw).hexdigest() == record["raw_sha256"]
            assert raw in backend.provider_outputs
            assert raw != normalized

    generate_dance_images(tmp_path, backend)
    assert (backend.generated, backend.edited) == (9, 15)

    raw_path = tmp_path / "raw" / "candidates" / cache["candidates"]["jump"]["raw_path"]
    raw_data = raw_path.read_bytes()
    raw_path.write_bytes(b"corrupt")
    with pytest.raises(CacheCorruptionError, match="cached raw image is corrupt"):
        generate_dance_images(tmp_path, backend)
    raw_path.write_bytes(raw_data)

    first.candidates[0].path.write_bytes(b"corrupt")
    with pytest.raises(CacheCorruptionError):
        generate_dance_images(tmp_path, backend)


def test_custom_output_raw_responses_are_ignored() -> None:
    repository = Path(__file__).parents[1]
    result = subprocess.run(
        [
            "git",
            "check-ignore",
            "--quiet",
            "--no-index",
            "custom-output/images/raw/provider-response.png",
        ],
        cwd=repository,
        check=False,
    )
    assert result.returncode == 0


def test_immutable_release_and_approval_binding(tmp_path: Path) -> None:
    release = publish_release(tmp_path, {"spec.json": '{"ok":true}'}, metadata={"stage": "spec"})
    assert release.release_id == release.release_digest
    assert load_current_release(tmp_path)["spec.json"] == b'{"ok":true}'
    repeated = publish_release(
        tmp_path, {"spec.json": '{"ok":true}'}, metadata={"stage": "spec"}
    )
    assert repeated.release_digest == release.release_digest
    with pytest.raises(ArtifactFormatError):
        publish_release(tmp_path / "casefold", {"A.txt": b"a", "a.TXT": b"b"})
    with pytest.raises(IntegrityError):
        (release.path / "spec.json").write_text("tampered", encoding="utf-8")
        load_current_release(tmp_path)

    artifact = {"release": release.release_digest}
    approval = create_approval(
        artifact,
        (),
        ({"release_id": release.release_id, "release_digest": release.release_digest},),
        artifact_version="fixture-v1",
        reviewer="fixture-reviewer",
        model="fixture",
        api_version="offline",
        normalizer_version="mode1-v1",
        stage=ApprovalStage.OCCURRENCES,
        reviewed_at="2026-01-01T00:00:00Z",
    )
    verify_approval(
        approval,
        artifact,
        (),
        ({"release_id": release.release_id, "release_digest": release.release_digest},),
        artifact_version="fixture-v1",
    )
    assert deserialize_approval(serialize_approval(approval)) == approval

    (release.path / "spec.json").write_text("tampered", encoding="utf-8")
    with pytest.raises(IntegrityError):
        load_current_release(tmp_path)


def test_release_recovers_when_pointer_publication_is_interrupted(
    tmp_path: Path, monkeypatch
) -> None:
    import friendship_dance_puzzle.artifact_io as artifact_io

    original = artifact_io.atomic_write_json

    def fail_pointer(*args, **kwargs):
        raise OSError("simulated pointer interruption")

    monkeypatch.setattr(artifact_io, "atomic_write_json", fail_pointer)
    with pytest.raises(OSError, match="pointer interruption"):
        publish_release(tmp_path, {"asset.txt": b"complete"})
    monkeypatch.setattr(artifact_io, "atomic_write_json", original)

    release = publish_release(tmp_path, {"asset.txt": b"complete"})
    assert load_current_release(tmp_path)["asset.txt"] == b"complete"
    assert release.path.is_dir()


def test_geometry_counts_reversal_and_wrong_fit_contract() -> None:
    geometry = generate_geometry("known-fixture-seed")
    report = validate_geometry(geometry, strict=True)
    assert report.valid
    assert (len(geometry.pieces), len(geometry.interior_edges),
            len(geometry.exterior_edges), len(geometry.edges)) == (30, 49, 22, 71)
    for edge in geometry.interior_edges:
        reversed_edge = reverse_edge(edge)
        assert reversed_edge.start == edge.end
        assert reversed_edge.end == edge.start
        assert tuple(segment.reversed() for segment in reversed(reversed_edge.segments)) == edge.segments
        assert edge.parameters is not None
        assert 18 <= edge.parameters.neck_width_mm <= 22
        assert 10 <= edge.parameters.depth_mm <= 14
        assert edge.parameters.bulb_width_mm >= 35
        assert edge.parameters.bulb_radius_mm >= 6
        baseline = edge.start.y if edge.orientation == "H" else edge.start.x
        bounds = [
            segment.bounds()
            for segment in edge.segments
        ]
        actual_depth = max(
            abs(value - baseline)
            for bound in bounds
            for value in (
                (bound[1], bound[3]) if edge.orientation == "H"
                else (bound[0], bound[2])
            )
        )
        assert actual_depth == pytest.approx(edge.parameters.depth_mm, abs=0.01)
        samples = sample_edge(edge)
        assert max(
            ((first.x - second.x) ** 2 + (first.y - second.y) ** 2) ** 0.5
            for first, second in zip(samples, samples[1:])
        ) <= 0.5 + 1e-9
    for piece in geometry.pieces:
        bounds = piece_bounds(geometry, piece.piece_id)
        assert bounds[2] - bounds[0] <= PIECE_AREA_WIDTH_MM
        assert bounds[3] - bounds[1] <= PIECE_AREA_HEIGHT_MM
    wrong_fits = wrong_fit_report(geometry)
    assert sum(result.accepted for row in wrong_fits.matrix.values()
               for result in row.values()) == 49
    assert wrong_fits.unsafe_nonmates == ()


@pytest.mark.parametrize("seed", [f"stress-{index}" for index in range(8)])
def test_geometry_seed_stress_is_valid_and_rejects_all_nonmates(seed: str) -> None:
    geometry = generate_geometry(seed)

    assert validate_geometry(geometry).valid
    assert wrong_fit_report(geometry).unsafe_nonmates == ()


def test_poster_content_and_fixture_pdf() -> None:
    poster = compose_poster(fixture_occurrence_assets())
    content = validate_content(poster, strict=False)
    assert content.valid
    assert poster.manifest.title == "Friendship Dance!"
    assert [placement.move for placement in poster.geometry.figures] == [
        move.value for move in MOVE_ORDER
    ]
    assert [placement.name for placement in poster.geometry.figures[:6]] == [
        "Stomp", "Clap", "Strong", "Frog", "Jump", "Hooray"
    ]
    preview = render_preview_png(poster)
    review = make_overlay_review(
        preview,
        geometry=generate_geometry("known-fixture-seed"),
        semantic_masks=poster.masks,
    )
    assert len(review.wrong_fit_csv.splitlines()) == 50
    geometry_report = json.loads(review.geometry_report)
    assert (
        geometry_report["wrong_fit"]["minimum_contiguous_overlap_mm"]
        == MIN_CONTIGUOUS_OVERLAP_MM
    )
    assert (
        geometry_report["wrong_fit"]["normal_mismatch_mm"]
        == NORMAL_MISMATCH_MM
    )
    pdf = build_pdf(review, poster)
    result = verify_pdf(pdf)
    assert result.ok, result.errors
