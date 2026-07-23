"""Project-page rendering without blocking the ASGI event loop."""

from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool

from project_store import ProjectRecord, ProjectStore
from prompt_resolver import PromptResolutionError, PromptResolver
from standee_geometry import recommend_stand_count
from web.keychain_ui import keychain_limits, keychain_ui_dimensions
from web.project_workflow_routes import artwork_candidates


def build_project_renderer(
    library: Any,
    manager: Any,
    templates: Jinja2Templates,
    store: ProjectStore,
):
    def resolve_project_characters(project: ProjectRecord):
        resolved: tuple[object, ...] = ()
        resolution_error = None
        try:
            resolved = PromptResolver(library).resolve(project.prompt).characters
        except PromptResolutionError as exc:
            resolution_error = str(exc)
        return library.list(), resolved, resolution_error

    async def project_context(
        request: Request,
        project: ProjectRecord,
        error: str | None,
        generation_status: dict[str, Any] | None,
    ) -> dict[str, Any]:
        status = generation_status or manager.snapshot(project.id).to_dict()
        if status["active"]:
            characters, resolved, resolution_error = (), (), None
        else:
            characters, resolved, resolution_error = await run_in_threadpool(
                resolve_project_characters,
                project,
            )
        keychain_dimensions = None
        if project.project_type == "keychain":
            keychain_dimensions = keychain_ui_dimensions(
                project.settings["width_mm"],
                project.settings["height_mm"],
                project.settings.get("hole_diameter_mm", 6.0),
                project.settings.get("safe_web_mm", 2.0),
            )
        standee_aspect_ratio = None
        if project.project_type == "standee" and project.assets:
            contour = await run_in_threadpool(store.contour, project.id)
            standee_aspect_ratio = contour.subject_aspect_ratio
        requested_step = request.query_params.get("step")
        try:
            step = int(requested_step) if requested_step else (5 if project.assets else 1)
        except ValueError:
            step = 1
        if status["active"] and requested_step is None:
            step = 2
        step = max(1, min(step, 5))
        if step >= 3 and not project.assets:
            step = 1
        return {
            "title": f"{project.project_type.title()} project",
            "project": project,
            "characters": characters,
            "resolved": resolved,
            "resolution_error": resolution_error,
            "error": error,
            "recommendation": (
                recommend_stand_count(float(project.settings["width_mm"]))
                if project.project_type == "standee"
                else None
            ),
            "has_result": bool(project.assets),
            "generation_status": status,
            "keychain_dimensions": keychain_dimensions,
            "keychain_limits": keychain_limits(),
            "standee_aspect_ratio": standee_aspect_ratio,
            "step": step,
            "artwork_candidates": (
                await run_in_threadpool(artwork_candidates, store, project.id)
                if project.project_type in {"keychain", "standee"}
                else ()
            ),
            "reusable_projects": tuple(
                candidate
                for candidate in await run_in_threadpool(store.list)
                if candidate.id != project.id and candidate.assets
            ) if project.project_type in {"keychain", "standee"} else (),
        }

    async def render_project(
        request: Request,
        project: ProjectRecord,
        error: str | None = None,
        status: int = 200,
        generation_status: dict[str, Any] | None = None,
    ):
        return templates.TemplateResponse(
            request=request,
            name="project_wizard.html",
            context=await project_context(
                request,
                project,
                error,
                generation_status,
            ),
            status_code=status,
        )

    return render_project
