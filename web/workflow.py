"""Application workflow composed from the public generation and geometry services."""

from __future__ import annotations

from typing import Any

from artwork import ArtworkRequest, ArtworkService
from contour import ContourExtractor
from generation_progress import (
    GenerationStage,
    ProgressCallback,
    ProgressEvent,
    emit_progress,
    stage_value,
)
from project_store import ProjectRecord, ProjectStore
from prompt_resolver import PromptResolver, ResolvedPrompt
from web.workflow_errors import WorkflowError
from web.workflow_steps import (
    build_and_commit,
    generate_artwork,
    materialize_characters,
)

def settings_for(project_type: str, values: dict[str, Any]) -> dict[str, Any]:
    """Normalize validated form values into stable project settings."""
    common = {
        "width_mm": float(values["width_mm"]),
        "height_mm": float(values["height_mm"]),
        "simplify_tolerance": float(values.get("simplify_tolerance", 0.002)),
        "padding": float(values.get("padding", 0.0)),
        "isolation_mode": values.get("isolation_mode", "alpha"),
    }
    if project_type == "keychain":
        common.update(
            hole_diameter_mm=float(values.get("hole_diameter_mm", 6.0)),
            safe_web_mm=float(values.get("safe_web_mm", 2.0)),
        )
    else:
        selected = values.get("stand_count")
        common.update(
            thickness_mm=float(values.get("thickness_mm", 3.0)),
            fit_allowance_mm=float(values.get("fit_allowance_mm", 1.0)),
            stand_depth_mm=float(values.get("stand_depth_mm", 35.0)),
            forward_depth_mm=float(values.get("forward_depth_mm", 10.0)),
            strip_height_mm=float(values.get("strip_height_mm", 20.0)),
            anchor_span_mm=float(values.get("anchor_span_mm", 30.0)),
            rear_overhang_mm=float(values.get("rear_overhang_mm", 5.0)),
            border_margin_mm=float(values.get("border_margin_mm", 7.0)),
            lock_aspect_ratio=bool(values.get("lock_aspect_ratio", False)),
            stand_count=None if selected in (None, "", "auto") else int(selected),
        )
    return common


class ProjectWorkflow:
    """Run one synchronous generation operation and commit only completed results."""

    def __init__(
        self,
        store: ProjectStore,
        library: object,
        artwork_service: ArtworkService | object | None,
        contour_extractor: ContourExtractor | None = None,
        identity_service: object | None = None,
    ) -> None:
        self.store = store
        self.library = library
        if artwork_service is None or hasattr(artwork_service, "generate"):
            self.artwork_service = artwork_service
        else:
            self.artwork_service = ArtworkService(
                artwork_service,
                library.reference_bytes,
            )
        self.contour_extractor = contour_extractor or ContourExtractor()
        self.identity_service = identity_service

    def generate(
        self,
        project: ProjectRecord,
        progress: ProgressCallback | None = None,
    ) -> ProjectRecord:
        if self.artwork_service is None:
            raise WorkflowError("Artwork generation is unavailable")
        self._emit(
            progress,
            GenerationStage.RESOLVING_PROMPT,
            "Resolving the scene prompt.",
        )
        resolved = PromptResolver(self.library).resolve(project.prompt)
        resolved = materialize_characters(
            resolved,
            project.style,
            self.identity_service,
            progress,
        )
        self._emit(
            progress,
            GenerationStage.GENERATING_COMPOSITION,
            "Generating the scene composition.",
        )
        artwork_preview_emitted = False

        def artwork_progress(event: ProgressEvent) -> None:
            nonlocal artwork_preview_emitted
            if (
                stage_value(event.stage) == GenerationStage.ARTWORK_READY.value
                and event.artwork_bytes
            ):
                artwork_preview_emitted = True
            if progress is not None:
                progress(event)

        result = generate_artwork(
            self.artwork_service,
            ArtworkRequest(
                resolved_prompt=resolved,
                style=project.style,
                characters=resolved.characters,
            ),
            artwork_progress,
        )
        if not artwork_preview_emitted:
            self._emit(
                progress,
                GenerationStage.ARTWORK_READY,
                "Artwork is ready for contour processing.",
                artwork_bytes=result.image_bytes,
            )
        return build_and_commit(
            self.store,
            self.contour_extractor,
            project,
            result.image_bytes,
            project.settings,
            resolved,
            progress,
        )

    def regenerate(
        self,
        project: ProjectRecord,
        progress: ProgressCallback | None = None,
    ) -> ProjectRecord:
        return self.generate(project, progress=progress)

    def rebuild(
        self,
        project: ProjectRecord,
        progress: ProgressCallback | None = None,
    ) -> ProjectRecord:
        artwork = self.store.asset_bytes(project.id, "artwork")
        return build_and_commit(
            self.store,
            self.contour_extractor,
            project,
            artwork,
            project.settings,
            None,
            progress,
        )

    def use_artwork(
        self,
        project: ProjectRecord,
        artwork: bytes,
        progress: ProgressCallback | None = None,
    ) -> ProjectRecord:
        return build_and_commit(
            self.store,
            self.contour_extractor,
            project,
            artwork,
            project.settings,
            None,
            progress,
        )

    @staticmethod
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

    @staticmethod
    def recommendation(project: ProjectRecord) -> int | None:
        if project.project_type != "standee":
            return None
        from standee_geometry import recommend_stand_count

        return recommend_stand_count(float(project.settings["width_mm"]))
