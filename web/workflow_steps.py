"""Progress-aware workflow steps kept separate from the public workflow facade."""

from __future__ import annotations

from dataclasses import replace
from inspect import Parameter, signature
from typing import Any, Callable

from artwork import ArtworkRequest
from character_identity import CharacterIdentityError, invoke_materializer
from contour import ContourExtractor
from generation_progress import (
    GenerationStage,
    ProgressCallback,
    ProgressEvent,
    approved_provider_message,
    emit_progress,
    safe_character_name,
    stage_value,
)
from geometry import KeychainRequest, StandeeRequest, build_keychain, build_standee
from layout import layout_geometry
from project_store import ProjectRecord, ProjectStore
from prompt_resolver import ResolvedPrompt
from vector_export import export_layout
from web.workflow_errors import WorkflowError
from web.standee_sizing import resolve_standee_settings


def build_project_geometry(
    project_type: str,
    settings: dict[str, Any],
    contour: object,
):
    if project_type == "keychain":
        return build_keychain(
            contour,
            KeychainRequest(
                settings["width_mm"],
                settings["height_mm"],
                settings.get("hole_diameter_mm", 6.0),
                settings.get("safe_web_mm", 2.0),
            ),
        )
    return build_standee(
        contour,
        StandeeRequest(
            width_mm=settings["width_mm"],
            height_mm=settings["height_mm"],
            thickness_mm=settings["thickness_mm"],
            fit_allowance_mm=settings["fit_allowance_mm"],
            stand_count=settings["stand_count"],
            stand_depth_mm=settings.get("stand_depth_mm", 35.0),
            forward_depth_mm=settings.get("forward_depth_mm", 10.0),
            strip_height_mm=settings.get("strip_height_mm", 20.0),
            anchor_span_mm=settings.get("anchor_span_mm", 30.0),
            rear_overhang_mm=settings.get("rear_overhang_mm", 5.0),
            border_margin_mm=settings.get("border_margin_mm", 7.0),
        ),
    )


def materialize_characters(
    resolved: ResolvedPrompt,
    style: str,
    identity_service: object | None,
    progress: ProgressCallback | None,
) -> ResolvedPrompt:
    if not resolved.characters:
        _emit(progress, GenerationStage.PREPARING_CHARACTER_IDENTITY,
              "No referenced character identities need preparation.")
        _emit(progress, GenerationStage.GENERATING_CANONICAL_REFERENCE,
              "No canonical character references are required.")
        _emit(progress, GenerationStage.ENRICHING_IDENTITY,
              "No character identity enrichment is required.")
        return resolved
    complete = []
    total = len(resolved.characters)
    preparation_stage = (
        GenerationStage.PREPARING_CHARACTER_IDENTITIES
        if total > 1
        else GenerationStage.PREPARING_CHARACTER_IDENTITY
    )
    for ordinal, record in enumerate(resolved.characters, start=1):
        name = safe_character_name(record.name)
        _emit(
            progress,
            preparation_stage,
            f"Preparing character {name} ({ordinal} of {total}).",
            percent=10 + int((ordinal - 1) * 25 / total),
        )
        seen: set[str] = set()

        def character_progress(event: object) -> None:
            try:
                stage = stage_value(event.stage) if isinstance(event, ProgressEvent) else ""
            except (TypeError, ValueError):
                stage = ""
            if stage in {
                GenerationStage.GENERATING_CANONICAL_REFERENCE.value,
                GenerationStage.ENRICHING_IDENTITY.value,
            }:
                seen.add(stage)
            detail = {
                GenerationStage.GENERATING_CANONICAL_REFERENCE.value: (
                    "Generating canonical reference."
                ),
                GenerationStage.ENRICHING_IDENTITY.value: "Enriching identity.",
            }.get(stage, "Preparing character identity.")
            step = 0 if not stage else (
                1
                if stage == GenerationStage.GENERATING_CANONICAL_REFERENCE.value
                else 2
            )
            detail_stage = (
                GenerationStage(stage)
                if total == 1
                and stage
                in {
                    GenerationStage.GENERATING_CANONICAL_REFERENCE.value,
                    GenerationStage.ENRICHING_IDENTITY.value,
                }
                else preparation_stage
            )
            _emit(
                progress,
                detail_stage,
                f"{name} ({ordinal} of {total}): {detail}",
                percent=10 + int(
                    ((ordinal - 1) * 3 + step) * 25 / (total * 3)
                ),
            )

        if identity_service is None:
            if not record.is_complete:
                raise WorkflowError(
                    f"Character '{record.name}' is incomplete and identity "
                    "materialization is unavailable"
                )
            complete.append(record)
        else:
            try:
                updated = invoke_materializer(
                    identity_service,
                    record,
                    style,
                    progress=character_progress,
                )
            except WorkflowError:
                raise
            except Exception as exc:
                safe = CharacterIdentityError.from_exception(
                    record.name, exc, "identity materialization"
                )
                raise WorkflowError(str(safe)) from exc
            if (
                getattr(updated, "id", None) != record.id
                or getattr(updated, "slug", None) != record.slug
                or not getattr(updated, "is_complete", False)
            ):
                raise WorkflowError(
                    f"Character '{record.name}' identity materialization returned "
                    "an incomplete or different record"
                )
            complete.append(updated)
        if GenerationStage.GENERATING_CANONICAL_REFERENCE.value not in seen:
            _emit(
                progress,
                preparation_stage if total > 1 else GenerationStage.GENERATING_CANONICAL_REFERENCE,
                f"Generating canonical reference for {name} ({ordinal} of {total}).",
                percent=10 + int((ordinal * 3 - 2) * 25 / (total * 3)),
            )
        if GenerationStage.ENRICHING_IDENTITY.value not in seen:
            _emit(
                progress,
                preparation_stage if total > 1 else GenerationStage.ENRICHING_IDENTITY,
                f"Enriching identity for {name} ({ordinal} of {total}).",
                percent=10 + int((ordinal * 3 - 1) * 25 / (total * 3)),
            )
    return ResolvedPrompt(resolved.text, tuple(complete))


def build_and_commit(
    store: ProjectStore,
    contour_extractor: ContourExtractor,
    project: ProjectRecord,
    artwork: bytes,
    settings: dict[str, Any],
    resolved: object | None,
    progress: ProgressCallback | None,
) -> ProjectRecord:
    _emit(progress, GenerationStage.EXTRACTING_CONTOUR, "Extracting the artwork contour.")
    contour = contour_extractor.extract(
        artwork,
        isolation_mode=settings["isolation_mode"],
        simplify_tolerance=settings["simplify_tolerance"],
        padding=settings["padding"],
    )
    effective_settings = (
        resolve_standee_settings(
            settings,
            contour.subject_aspect_ratio,
        )
        if project.project_type == "standee"
        else dict(settings)
    )
    candidate = replace(project, settings=effective_settings)
    _emit(
        progress,
        GenerationStage.BUILDING_GEOMETRY,
        f"Building {project.project_type} geometry.",
    )
    geometry = build_project_geometry(
        project.project_type,
        effective_settings,
        contour,
    )
    _emit(progress, GenerationStage.LAYOUT_A4_PAGES, "Laying out exact-size A4 pages.")
    layout = layout_geometry(geometry)
    _emit(progress, GenerationStage.EXPORTING, "Exporting the PDF and preview.")
    rendered = export_layout(layout, artwork_bytes=artwork)
    resolved_characters = project.resolved_characters
    if resolved is not None:
        resolved_characters = tuple(
            {"id": record.id, "name": record.name, "slug": record.slug}
            for record in resolved.characters
        )
    _emit(
        progress,
        GenerationStage.COMMITTING,
        "Committing the completed project generation.",
    )
    return store.commit_generation(
        project.id,
        artwork=artwork,
        contour=contour,
        pdf=rendered.pdf_bytes,
        preview_png=rendered.preview_pngs()[0],
        preview_svg=rendered.svg_pages[0],
        resolved_characters=tuple(resolved_characters),
        candidate=candidate,
    )


def generate_artwork(service: object, request: ArtworkRequest, progress: ProgressCallback):
    generate = service.generate
    try:
        parameters = signature(generate).parameters.values()
    except (TypeError, ValueError):
        parameters = ()
    accepts_progress = any(
        parameter.name == "progress"
        or parameter.kind is Parameter.VAR_KEYWORD
        for parameter in parameters
    )
    if accepts_progress:
        return generate(request, progress=_provider_artwork_progress(progress))
    return generate(request)


def _provider_artwork_progress(progress: ProgressCallback) -> Callable[[object], None]:
    def receive(event: object) -> None:
        stage = GenerationStage.GENERATING_COMPOSITION
        preview = None
        if isinstance(event, ProgressEvent):
            try:
                candidate = GenerationStage(stage_value(event.stage))
            except (TypeError, ValueError):
                candidate = stage
            if candidate is GenerationStage.ARTWORK_READY:
                stage = candidate
                preview = event.artwork_bytes
        progress(
            ProgressEvent(
                stage,
                approved_provider_message(stage),
                artwork_bytes=preview,
                provider_derived=True,
            )
        )

    return receive


def _emit(
    callback: ProgressCallback | None,
    stage: GenerationStage,
    message: str,
    *,
    percent: int | None = None,
    artwork_bytes: bytes | None = None,
) -> None:
    emit_progress(
        callback,
        stage,
        message,
        percent=percent,
        artwork_bytes=artwork_bytes,
    )
