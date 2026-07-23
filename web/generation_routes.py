"""HTTP boundary for admitting generation jobs and reading their progress."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response
from starlette.concurrency import run_in_threadpool
from starlette.responses import RedirectResponse

from project_store import ProjectNotFoundError, ProjectStore, ProjectStoreError
from web.forms import FormValidationError, project_inputs
from web.generation_job_models import (
    DuplicateGenerationJobError,
    GenerationJobCapacityError,
    GenerationManagerShutdownError,
)
from web.generation_jobs import GenerationJobManager
from web.workflow import ProjectWorkflow


def register_generation_routes(
    app: FastAPI,
    *,
    store: ProjectStore,
    manager: GenerationJobManager,
    workflow_factory: Callable[[], ProjectWorkflow],
    render_project: Callable[..., Any],
    error_formatter: Callable[[Exception], str],
) -> None:
    async def run_generation(
        request: Request,
        project_id: str,
        regenerate: bool = False,
    ) -> RedirectResponse:
        lease = None
        try:
            lease = manager.begin_generation(project_id)
            submitted = dict(await request.form())
            project = await run_in_threadpool(store.get, project_id)
            if regenerate and not submitted:
                candidate = project
            else:
                saved = {
                    "prompt": project.prompt,
                    "style": project.style,
                    **project.settings,
                    "stand_count": (
                        "auto"
                        if project.settings.get("stand_count") is None
                        else str(project.settings["stand_count"])
                    ),
                }
                _, prompt, style, settings = project_inputs(
                    {**saved, **submitted, "project_type": project.project_type}
                )
                candidate = await run_in_threadpool(
                    store.save_inputs,
                    project.id,
                    prompt=prompt,
                    style=style,
                    settings=settings,
                )
            method_name = "regenerate" if regenerate else "generate"

            def operation(progress):
                method = getattr(workflow_factory(), method_name)
                return method(candidate, progress=progress)

            manager.start(project.id, operation, reservation=lease)
            lease = None
            return RedirectResponse(
                f"{request.url_for('project', project_id=project.id)}?step=2",
                status_code=303,
            )
        except ProjectNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except DuplicateGenerationJobError:
            project = await run_in_threadpool(store.get, project_id)
            return await render_project(
                request,
                project,
                "Generation is already in progress for this project.",
                409,
            )
        except GenerationJobCapacityError:
            project = await run_in_threadpool(store.get, project_id)
            return await render_project(
                request,
                project,
                "Generation history is full; wait for existing jobs to finish.",
                503,
            )
        except GenerationManagerShutdownError:
            project = await run_in_threadpool(store.get, project_id)
            return await render_project(
                request,
                project,
                "The server is shutting down; new generation is unavailable.",
                503,
            )
        except (FormValidationError, ProjectStoreError) as exc:
            project = await run_in_threadpool(store.get, project_id)
            return await render_project(
                request,
                project,
                error_formatter(exc),
                422,
            )
        finally:
            if lease is not None:
                lease.release()

    app.add_api_route(
        "/projects/{project_id}/generate",
        run_generation,
        methods=["POST"],
        name="generate_project",
    )

    async def regenerate_project(request: Request, project_id: str):
        return await run_generation(request, project_id, True)

    app.add_api_route(
        "/projects/{project_id}/regenerate",
        regenerate_project,
        methods=["POST"],
        name="regenerate_project",
    )

    async def generation_status(request: Request, project_id: str) -> dict[str, Any]:
        status = manager.snapshot(project_id).to_dict()
        status.update(
            project_url=str(request.url_for("project", project_id=project_id)),
            reload_url=(
                f"{request.url_for('project', project_id=project_id)}?step=2"
            ),
            preview_url=str(
                request.url_for("generation_preview", project_id=project_id)
            ),
            committed_assets_available=status["state"] == "complete",
        )
        return status

    app.add_api_route(
        "/projects/{project_id}/generation-status",
        generation_status,
        methods=["GET"],
        name="generation_status",
    )
    app.add_api_route(
        "/projects/{project_id}/status",
        generation_status,
        methods=["GET"],
        name="project_generation_status",
    )

    async def generation_preview(request: Request, project_id: str) -> Response:
        job_id = request.query_params.get("job_id")
        content = manager.preview(project_id, job_id=job_id)
        if content is None:
            raise HTTPException(status_code=404, detail="No transient artwork preview is available.")
        return Response(content, media_type="image/png")

    app.add_api_route(
        "/projects/{project_id}/generation-preview.png",
        generation_preview,
        methods=["GET"],
        name="generation_preview",
    )
    app.add_api_route(
        "/projects/{project_id}/artwork-preview.png",
        generation_preview,
        methods=["GET"],
        name="artwork_generation_preview",
    )

    async def project_asset(project_id: str, asset: str) -> Response:
        try:
            content = await run_in_threadpool(store.asset_bytes, project_id, asset)
        except ProjectStoreError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        media = {
            "artwork": "image/png",
            "preview_png": "image/png",
            "preview_svg": "image/svg+xml",
            "pdf": "application/pdf",
        }[asset]
        return Response(content, media_type=media)

    @app.get("/projects/{project_id}/artwork.png", name="project_artwork")
    async def project_artwork(project_id: str):
        return await project_asset(project_id, "artwork")

    @app.get("/projects/{project_id}/preview.png", name="project_preview")
    async def project_preview(project_id: str):
        return await project_asset(project_id, "preview_png")

    @app.get("/projects/{project_id}/download.pdf", name="project_pdf")
    @app.get("/projects/{project_id}/pdf", name="project_pdf_alias")
    async def project_pdf(project_id: str):
        response = await project_asset(project_id, "pdf")
        response.headers["Content-Disposition"] = 'attachment; filename="chompsaw-project.pdf"'
        return response
