from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from importlib.resources import files
import json
import math
from pathlib import Path
import subprocess

import pytest
from PIL import Image, ImageDraw, ImageFont

import friendship_dance_puzzle.images as image_module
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
from friendship_dance_puzzle.geometry import (
    MIN_BROAD_NECK_RATIO,
    _schema4_printed_depth,
    apply_manual_h_2_1_rounded_tab_override,
    generate_geometry,
    piece_boundary_edges,
    reverse_edge,
)
from friendship_dance_puzzle.geometry import piece_bounds
from friendship_dance_puzzle.geometry import (
    NONMATE_CONTIGUOUS_MISMATCH_MIN_MM,
    NONMATE_NORMAL_MISMATCH_MIN_MM,
    NONMATE_RMS_MIN_MM,
)
from friendship_dance_puzzle.geometry_validation import (
    conservative_nonmate_measurements,
    nonmate_safety_passes,
    nonmate_safety_rejection_reasons,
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
    CANONICAL_FIGURE_CONSTRAINTS,
    OCCURRENCE_PROMPT_VERSION,
    PROMPT_VERSION,
    SHARED_COLORING_STYLE,
    CacheCorruptionError,
    build_occurrence_prompt,
    build_pose_prompt,
    generate_dance_images,
    normalize_png,
)
from friendship_dance_puzzle.poster import (
    caption_anchor,
    caption_rects,
    compose_poster,
    fixture_occurrence_assets,
    render_preview_png,
)
from friendship_dance_puzzle.render_pdf import build_pdf
from friendship_dance_puzzle.render_preview import (
    OverlayReview,
    _geometry_records,
    _render_overlay,
    make_overlay_review,
)
from friendship_dance_puzzle.spec import (
    BodySupport,
    DanceMove,
    HOORAY,
    MOVE_ORDER,
    SubjectOrientation,
    build_spec,
    occurrence_rendering_contract,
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


def test_pose_contracts_require_dynamic_full_body_human_actions() -> None:
    poses = {pose.move: pose for pose in build_spec().poses}

    assert all(pose.support is BodySupport.STANDING for pose in poses.values())
    assert all(
        pose.lower_body_action
        == "Show the complete human figure from head through both feet with a comfortable white margin."
        for pose in poses.values()
    )
    assert poses[DanceMove.JUMP].body_action == (
        "unmistakably airborne with both feet off the ground and knees bent"
    )
    assert poses[DanceMove.STOMP].orientation is SubjectOrientation.FORWARD
    assert "impact marks" in poses[DanceMove.STOMP].hand_action
    assert "curved outline motion lines" in poses[DanceMove.SPIN].hand_action
    assert poses[DanceMove.FROG].orientation is SubjectOrientation.FORWARD
    assert "no frog, animal, mascot, toy, prop, costume, or second figure" in poses[
        DanceMove.FROG
    ].exclusions
    assert "standing upright" in poses[DanceMove.HOORAY].body_action
    assert "subject-right arm bends upward and subject-left arm bends downward" in poses[
        DanceMove.STRONG
    ].arm_action
    assert "subject-right arm extends diagonally" in poses[DanceMove.FINISH].arm_action
    assert "standing full-body self-hug" in poses[DanceMove.HUG].body_action
    assert "standing full-body active clap" in poses[DanceMove.CLAP].body_action


def test_pose_prompts_apply_shared_style_and_move_specific_contracts() -> None:
    required_style = (
        "clean bold black outlines",
        "white interior open coloring areas",
        "Never use a silhouette",
        "solid-black body or clothing mass",
        "exactly one full-body human child",
        "No chair, wheelchair, mobility aid, prop, animal, mascot, costume, or second figure",
    )

    assert PROMPT_VERSION == "friendship-dance-canonical-prompt-v2"
    for pose in build_spec().poses:
        prompt = build_pose_prompt(pose)
        assert pose.body_action in prompt
        assert pose.arm_action in prompt
        assert pose.hand_action in prompt
        assert pose.lower_body_action in prompt
        assert all(exclusion in prompt for exclusion in pose.exclusions)
        assert all(requirement in prompt for requirement in required_style)
        assert CANONICAL_FIGURE_CONSTRAINTS in prompt
        assert SHARED_COLORING_STYLE in prompt


def test_occurrence_prompt_preserves_profile_adaptations() -> None:
    spec = build_spec()
    wheelchair = spec.occurrences[2]
    spin = spec.occurrences[6]

    wheelchair_prompt = build_occurrence_prompt(spec, wheelchair)
    spin_prompt = build_occurrence_prompt(spec, spin)

    assert wheelchair.metadata.orientation.value in wheelchair_prompt
    assert wheelchair.metadata.lower_body_adaptation in wheelchair_prompt
    assert "A wheelchair is permitted only because this occurrence profile requests it." in wheelchair_prompt
    assert spin.metadata.orientation.value in spin_prompt
    assert spin.metadata.lower_body_adaptation in spin_prompt
    assert "No chair, wheelchair, or mobility aid." in spin_prompt


def test_rejected_occurrence_profiles_require_unfilled_outline_skin() -> None:
    spec = build_spec()
    contracts = {item.occurrence: item for item in spec.rendering_contracts}
    corrected = (1, 2, 3, 4, 6, 7, 9, 11, 14)

    assert tuple(contracts) == corrected
    for occurrence in spec.occurrences:
        contract = occurrence_rendering_contract(spec, occurrence)
        prompt = build_occurrence_prompt(spec, occurrence)
        if occurrence.occurrence in corrected:
            assert contract is not None
            assert contract.version == "outline-skin-v1"
            assert contract.instruction in prompt
            assert "All exposed skin" in prompt
            assert "white unfilled paper" in prompt
            assert "solid-black skin" in prompt
            assert "stereotype or use costume as ethnicity" in prompt
        else:
            assert contract is None
            assert "white unfilled paper" not in prompt

    assert "hearing aid clearly visible" in contracts[2].instruction
    assert "Exactly one human child total" in contracts[2].instruction
    assert "exactly one fully visible wheelchair" in contracts[3].instruction
    assert "Never add a standing child" in contracts[3].instruction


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
    for record in cache["occurrences"].values():
        assert record["prompt_sha256"]
        assert record["spec_slice_sha256"]
        assert record["contract_version"]
        assert record["backend_cache_id"] == backend.identity.cache_id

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


def test_cache_identity_is_surgical_for_occurrence_profile_changes(
    tmp_path: Path, monkeypatch
) -> None:
    class CountingBackend(FixtureDanceBackend):
        def __init__(self) -> None:
            self.generated = 0
            self.edited = 0

        def generate_image(self, prompt: str, size: str = "1024x1536") -> bytes:
            self.generated += 1
            return super().generate_image(prompt, size)

        def edit_image(self, reference_png: bytes, prompt: str,
                       size: str = "1024x1536") -> bytes:
            self.edited += 1
            return super().edit_image(reference_png, prompt, size)

    backend = CountingBackend()
    generate_dance_images(tmp_path, backend)
    assert (backend.generated, backend.edited) == (9, 15)

    monkeypatch.setattr(image_module, "PROMPT_VERSION", "friendship-dance-canonical-prompt-test")
    generate_dance_images(tmp_path, backend)
    assert (backend.generated, backend.edited) == (18, 15)

    monkeypatch.setattr(
        image_module,
        "OCCURRENCE_PROMPT_VERSION",
        "friendship-dance-occurrence-prompt-test",
    )
    generate_dance_images(tmp_path, backend)
    assert (backend.generated, backend.edited) == (18, 30)

    spec = build_spec()
    cache_before = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    unaffected_before = dict(cache_before["occurrences"]["5"])
    updated_profile = replace(spec.profiles[0], name="Updated occurrence profile")
    updated_spec = replace(spec, profiles=(updated_profile, *spec.profiles[1:]))
    generate_dance_images(tmp_path, backend, spec=updated_spec)
    assert (backend.generated, backend.edited) == (18, 31)
    cache_after = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    unaffected_after = cache_after["occurrences"]["5"]
    assert {
        key: unaffected_after[key]
        for key in ("path", "sha256", "raw_path", "raw_sha256", "reference_sha256")
    } == {
        key: unaffected_before[key]
        for key in ("path", "sha256", "raw_path", "raw_sha256", "reference_sha256")
    }


def test_legacy_occurrence_cache_is_migrated_without_regenerating_unaffected_assets(
    tmp_path: Path,
) -> None:
    class CountingBackend(FixtureDanceBackend):
        def __init__(self) -> None:
            self.generated = 0
            self.edited = 0

        def generate_image(self, prompt: str, size: str = "1024x1536") -> bytes:
            self.generated += 1
            return super().generate_image(prompt, size)

        def edit_image(self, reference_png: bytes, prompt: str,
                       size: str = "1024x1536") -> bytes:
            self.edited += 1
            return super().edit_image(reference_png, prompt, size)

    backend = CountingBackend()
    generate_dance_images(tmp_path, backend)
    cache_path = tmp_path / "manifest.json"
    cache = json.loads(cache_path.read_text(encoding="utf-8"))
    legacy = cache["occurrences"]["5"]
    legacy.pop("prompt_sha256")
    legacy.pop("spec_slice_sha256")
    legacy.pop("contract_version")
    legacy.pop("backend_cache_id")
    occurrence = build_spec().occurrences[4]
    prompt = build_occurrence_prompt(build_spec(), occurrence)
    identity = backend.identity
    legacy["cache_key"] = sha256(
        (
            f"occurrence|{identity.cache_id}|friendship-dance-mode1-v1|"
            f"friendship-dance-canonical-prompt-v2|"
            f"1a3e8d84aee32c71ca618ee03a4f9b9ccf9e1274024dd270b8420f3b71a56ff0|"
            f"5|{legacy['reference_sha256']}|{prompt}"
        ).encode("utf-8")
    ).hexdigest()
    cache_path.write_text(json.dumps(cache), encoding="utf-8")

    generate_dance_images(tmp_path, backend, regenerate_occurrences=(1,))
    assert (backend.generated, backend.edited) == (9, 16)
    migrated = json.loads(cache_path.read_text(encoding="utf-8"))["occurrences"]["5"]
    assert migrated["path"] == legacy["path"]
    assert migrated["sha256"] == legacy["sha256"]
    assert migrated["raw_path"] == legacy["raw_path"]
    assert migrated["raw_sha256"] == legacy["raw_sha256"]
    assert migrated["prompt_sha256"]
    assert migrated["spec_slice_sha256"]
    assert migrated["contract_version"] == "occurrence-contract-v1"
    assert migrated["backend_cache_id"] == identity.cache_id
    assert OCCURRENCE_PROMPT_VERSION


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
    assert (geometry.columns, geometry.rows) == (5, 6)
    assert (geometry.page_width_mm, geometry.page_height_mm) == (714.0, 1224.72)
    assert geometry.scale_mm_per_unit == 0.84
    assert (len(geometry.pieces), len(geometry.interior_edges),
            len(geometry.exterior_edges), len(geometry.edges)) == (30, 49, 22, 71)
    for edge in geometry.interior_edges:
        reversed_edge = reverse_edge(edge)
        assert reversed_edge.start == edge.end
        assert reversed_edge.end == edge.start
        assert tuple(segment.reversed() for segment in reversed(reversed_edge.segments)) == edge.segments
        assert edge.parameters is not None
        assert edge.parameters.neck_width_mm >= MIN_BROAD_NECK_RATIO * (
            edge.end.x - edge.start.x if edge.orientation == "H" else edge.end.y - edge.start.y
        )
        assert edge.parameters.printed_neck_width_mm >= edge.parameters.neck_width_mm
        assert edge.parameters.printed_depth_mm >= 1.95 * _schema4_printed_depth(
            "known-fixture-seed", edge.edge_id, edge.parameters.legacy_candidate_id
        )
        assert edge.parameters.min_curvature_radius_mm >= 3
        assert edge.parameters.cusp_free
        assert edge.parameters.bulb_width_mm >= edge.parameters.neck_width_mm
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
        assert actual_depth == pytest.approx(edge.parameters.printed_depth_mm, abs=0.01)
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
    assert len({edge.parameters.shape_code.split("-")[0] for edge in geometry.interior_edges}) > 1
    for edge_id, row in wrong_fits.matrix.items():
        for other_id, result in row.items():
            if edge_id == other_id or not result.compatible:
                continue
            assert result.safe_wrong_fit == nonmate_safety_passes(
                result.rms_mismatch_mm,
                result.contiguous_mismatch_over_6mm_length,
            )
            assert result.rejection_reasons == nonmate_safety_rejection_reasons(
                result.rms_mismatch_mm,
                result.contiguous_mismatch_over_6mm_length,
            )

    conservative = conservative_nonmate_measurements(
        (3.1, 10.0, 30.0, 7.0),
        (3.2, 10.0, 10.0, 7.0),
    )
    assert conservative[2] == 10.0
    assert not nonmate_safety_passes(conservative[0], conservative[2])
    assert nonmate_safety_rejection_reasons(conservative[0], conservative[2]) == (
        "contiguous_mismatch_over_6mm_length_below_15mm",
    )
    assert not nonmate_safety_passes(0.17, 0.62)
    assert nonmate_safety_passes(3.0, 15.0)
    assert not nonmate_safety_passes(2.999999, 15.0)
    assert not nonmate_safety_passes(3.0, 14.999999)

    assert generate_geometry("friendship-dance").edge(
        "H:3:3"
    ).parameters.candidate_id == 28


def test_manual_h_2_1_override_is_symmetric_and_changes_no_other_edge() -> None:
    baseline = generate_geometry(enforce_nonmate_safety=False)
    candidate = apply_manual_h_2_1_rounded_tab_override(baseline)
    target = candidate.edge("H:2:1")

    assert len(candidate.pieces) == 30
    assert target.parameters.shape_code == "manual-rounded-tab-H-2-1"
    assert target.parameters.printed_depth_mm == 22.0
    assert target.parameters.printed_neck_width_mm == 84.0
    assert all(
        before.as_dict() == after.as_dict()
        for before, after in zip(baseline.edges, candidate.edges)
        if before.edge_id != "H:2:1"
    )
    bottom = next(
        edge for edge in piece_boundary_edges(candidate, "P:1:1")
        if edge.edge_id == "H:2:1"
    )
    top = next(
        edge for edge in piece_boundary_edges(candidate, "P:2:1")
        if edge.edge_id == "H:2:1"
    )
    assert bottom.segments == tuple(
        segment.reversed() for segment in reversed(top.segments)
    )
    points = sample_edge(target, step_mm=0.25)
    assert max(point.y for point in points) - target.start.y == pytest.approx(22.0)
    assert all(math.isfinite(value) for point in points for value in (point.x, point.y))
    assert all(first.x <= second.x for first, second in zip(points, points[1:]))


@pytest.mark.parametrize("seed", [f"stress-{index}" for index in range(20)])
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
    assert poster.geometry.common_ink_height_mm > 100
    assert all(
        placement.rect.height_mm == poster.geometry.common_ink_height_mm
        for placement in poster.geometry.figures
    )
    assert max(
        placement.rect.width_mm for placement in poster.geometry.figures
    ) == pytest.approx(poster.geometry.max_ink_width_mm)
    centres = [
        placement.rect.x_mm + placement.rect.width_mm / 2
        for placement in poster.geometry.figures[:3]
    ]
    row_centres = [
        poster.geometry.figures[index].rect.y_mm
        + poster.geometry.figures[index].rect.height_mm / 2
        for index in (0, 3, 6, 9, 12)
    ]
    assert poster.geometry.third_column_offset_mm == 0
    assert centres[1] == poster.geometry.center_seam_mm
    assert len({round(centres[index + 1] - centres[index], 6) for index in range(2)}) == 1
    assert len({round(row_centres[index + 1] - row_centres[index], 6) for index in range(4)}) == 1
    assert poster.manifest.motif_bindings == ()
    assert poster.manifest.motif_placements == ()
    assert poster.manifest.render_metadata == {
        "pixels_per_mm": 10,
        "width_px": 8500,
        "height_px": 14580,
        "mode": "1",
        "threshold": 200,
        "resample": "lanczos",
        "dither": "none",
        "minimum_effective_ppi": 180,
        "title_font_size_mm": 96.0,
        "caption_font_size_mm": 36.0,
        "caption_horizontal_scale": 1.0,
        "fonts": poster.manifest.render_metadata["fonts"],
    }
    assert all(item["sha256"] for item in poster.manifest.render_metadata["fonts"])
    assert min(
        min(1024 * 25.4 / placement.rect.width_mm, 1536 * 25.4 / placement.rect.height_mm)
        for placement in poster.geometry.figures
    ) >= 180
    assert 164.5 <= poster.geometry.common_ink_height_mm <= 165.5
    assert poster.geometry.figures[0].rect.y_mm == 186.0
    assert all(
        next_placement.rect.y_mm - caption_rects(placement, poster.geometry.center_seam_mm)[1].bottom_mm <= 45
        for placement, next_placement in zip(poster.geometry.figures, poster.geometry.figures[3:])
    )
    fredoka = ImageFont.truetype(
        str(files("friendship_dance_puzzle").joinpath("data", "fonts", "Fredoka-Variable.ttf")),
        36,
    )
    for caption in ("4 Frog", "3 Strong", "11 Hug"):
        bounds = fredoka.getbbox(caption)
        assert bounds[3] - bounds[1] <= 34
        assert 40 - (bounds[3] - bounds[1]) >= 6
    for placement in poster.geometry.figures:
        caption_width = fredoka.getbbox(placement.caption)[2]
        anchor_x, anchor = caption_anchor(placement)
        assert anchor == "middle"
        assert anchor_x == placement.rect.x_mm + placement.rect.width_mm / 2
        assert f'x="{anchor_x:g}"' in poster.svg
        left = anchor_x - caption_width / 2
        right = anchor_x + caption_width / 2
        assert 0 <= left <= right <= poster.geometry.size.width_mm
    title_bounds = ImageFont.truetype(
        str(files("friendship_dance_puzzle").joinpath("data", "fonts", "Fredoka-Variable.ttf")),
        96,
    ).getbbox("Friendship Dance!")
    assert title_bounds[3] - title_bounds[1] >= 85
    assert title_bounds[2] - title_bounds[0] <= 780
    assert 'stroke="black"' in poster.svg
    assert ">01<" not in poster.svg
    assert ">1 Stomp<" in poster.svg
    assert "textLength" not in poster.svg
    assert "lengthAdjust" not in poster.svg
    assert tuple(item.text for item in poster.manifest.text_items) == (
        "Friendship Dance!",
        *tuple(f"{index} {move_label(move)}" for index, move in enumerate(MOVE_ORDER, 1)),
    )
    display = {item["sequence"]: item for item in poster.manifest.display_mapping}
    assert (display[3]["caption_occurrence"], display[3]["display_occurrence"]) == (3, 10)
    assert (display[10]["caption_occurrence"], display[10]["display_occurrence"]) == (10, 3)
    invalid_text = replace(
        poster,
        manifest=replace(
            poster.manifest,
            text_items=(
                *poster.manifest.text_items,
                type(poster.manifest.text_items[0])(
                    "extra", "Dance!", poster.geometry.title_rect
                ),
            ),
        ),
    )
    assert not validate_content(invalid_text, strict=False).valid
    preview = render_preview_png(poster)
    with Image.open(BytesIO(preview)) as image:
        assert image.size == (8500, 14580)
        assert image.mode == "1"
        for placement in poster.geometry.figures:
            centre = placement.rect.x_mm + placement.rect.width_mm / 2
            left = round((centre - 130) * 10)
            top = round((placement.rect.bottom_mm + 10) * 10)
            crop = image.crop((left, top, left + 2600, top + 400))
            bounds = crop.point(lambda value: 255 if value == 0 else 0).getbbox()
            assert bounds is not None
            ink_centre = (left + (bounds[0] + bounds[2]) / 2) / 10
            assert abs(ink_centre - centre) <= 1


def test_piece_pages_embed_the_registered_poster_raster() -> None:
    """Piece content must be the approved poster image, never a second text layout."""
    from pypdf import PdfReader

    composition = compose_poster(fixture_occurrence_assets())
    poster = Image.new("RGB", (850, 1458), "white")
    draw = ImageDraw.Draw(poster)
    draw.text((16, 24), "Friendship Dance!", fill="black")
    draw.text((256, 700), "11 Hug", fill="black")
    png_stream = BytesIO()
    poster.save(png_stream, "PNG")
    poster_png = png_stream.getvalue()
    geometry = generate_geometry("registered-poster", enforce_nonmate_safety=False)
    review = OverlayReview(
        poster,
        _geometry_records(geometry, poster),
        "poster",
        "geometry",
        poster_png,
        "",
        poster_png,
        "{}",
        "",
        json.dumps({"physical_metrics": {"common_scale_mm_per_unit": 0.84}}),
    )

    with pytest.raises(ValueError, match="approved poster raster"):
        build_pdf(review, composition, approved_poster_png=poster_png)
    pdf = build_pdf(review, composition)
    reader = PdfReader(BytesIO(pdf))
    expected_pixels = poster.tobytes()
    for page_number in (2, 3, 8, 9, 31):
        page = reader.pages[page_number - 1]
        images = [
            item.image.convert("RGB")
            for item in page.images
            if item.image.size == poster.size
        ]
        assert len(images) == 1
        assert images[0].tobytes() == expected_pixels
        assert "Friendship Dance!" not in (page.extract_text() or "")
        assert "11 Hug" not in (page.extract_text() or "")


def test_overlay_review_uses_visible_review_colors() -> None:
    geometry = generate_geometry("known-fixture-seed")
    poster = Image.new("RGB", (850, 1458), "white")
    overlay = _render_overlay(poster, _geometry_records(geometry, poster), scale=1)

    with Image.open(BytesIO(overlay)) as image:
        colors = {
            color: count
            for count, color in image.convert("RGB").getcolors(maxcolors=1_000_000)
        }
    total = sum(colors.values())
    assert colors[(255, 255, 255)] / total > 0.5
    assert colors[(210, 0, 80)] > 0
    assert any(red > green * 1.5 and red > blue * 1.2 for red, green, blue in colors)
