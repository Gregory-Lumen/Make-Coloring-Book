"""FastAPI application for the local project workflow and job status UI."""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from PIL import Image
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.concurrency import run_in_threadpool
from starlette.responses import RedirectResponse

from artwork import ArtworkPipelineError
from character_identity import CharacterIdentityError
from character_library import CharacterLibrary
from contour import ContourError, ContourExtractor
from geometry_support import GeometryError
from project_store import (
    MalformedProjectError,
    ProjectNotFoundError,
    ProjectStore,
    ProjectStoreError,
)
from prompt import PromptAssemblyError
from prompt_resolver import PromptResolutionError
from vector_export import VectorExportError
from web.forms import FormValidationError, contour_updates, project_inputs
from web.contour_routes import register_contour_route
from web.character_routes import register_character_routes
from web.dependencies import build_workflow_dependencies
from web.generation_job_models import (
    DuplicateGenerationJobError,
    GenerationManagerShutdownError,
)
from web.generation_jobs import GenerationJobManager
from web.generation_routes import register_generation_routes
from web.middleware import ContourUploadLimitMiddleware
from web.keychain_ui import (
    keychain_limits,
    keychain_ui_dimensions,
    register_keychain_dimension_route,
)
from web.project_workflow_routes import register_project_workflow_routes
from web.project_page import build_project_renderer
from web.project_logistics import register_project_logistics
from web.workflow import ProjectWorkflow, WorkflowError

WEB_DIRECTORY = Path(__file__).parent
templates = Jinja2Templates(directory=WEB_DIRECTORY / "templates")
log = logging.getLogger(__name__)
MAX_CONTOUR_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_CONTOUR_REQUEST_BYTES = MAX_CONTOUR_UPLOAD_BYTES + 256 * 1024
MAX_CONTOUR_PIXELS = 25_000_000
MAX_CONTOUR_DIMENSION = 8_192
Image.MAX_IMAGE_PIXELS = MAX_CONTOUR_PIXELS


@asynccontextmanager
async def app_lifespan(app: FastAPI):
    try:
        yield
    finally:
        try:
            await asyncio.to_thread(app.state.generation_manager.shutdown, wait=True)
        finally:
            close_operations = []
            if getattr(app.state, "owns_character_library", False):
                close_operations.append(app.state.character_library.close)
            if getattr(app.state, "owns_project_store", False):
                close_operations.append(app.state.project_store.close)
            for close in close_operations:
                try:
                    await asyncio.to_thread(close)
                except Exception:
                    log.exception("Application-owned storage close failed")


def create_app(
    library_root: Path | str | None = None,
    project_root: Path | str | None = None,
    *,
    artwork_client: Any | None = None,
    image_client: Any | None = None,
    vision_client: Any | None = None,
    identity_service: Any | None = None,
    identity_service_factory: Any | None = None,
    project_store: ProjectStore | None = None,
    character_library: CharacterLibrary | None = None,
) -> FastAPI:
    app = FastAPI(
        title="ChompSaw Pattern Generator",
        version="0.2.0",
        lifespan=app_lifespan,
    )
    app.add_middleware(
        ContourUploadLimitMiddleware,
        max_body_bytes=MAX_CONTOUR_REQUEST_BYTES,
    )
    library = (
        character_library
        if character_library is not None
        else CharacterLibrary(library_root)
    )
    store = project_store if project_store is not None else ProjectStore(project_root)
    app.state.character_library = library
    app.state.project_store = store
    app.state.owns_character_library = character_library is None
    app.state.owns_project_store = project_store is None
    app.state.generation_manager = GenerationJobManager(error_formatter=_user_error)
    app.mount("/static", StaticFiles(directory=WEB_DIRECTORY / "static"), name="static")
    register_contour_route(
        app,
        extractor_factory=ContourExtractor,
        max_upload_bytes=MAX_CONTOUR_UPLOAD_BYTES,
        max_dimension=MAX_CONTOUR_DIMENSION,
        max_pixels=MAX_CONTOUR_PIXELS,
    )
    register_keychain_dimension_route(app)

    get_artwork_service, lazy_identity_service = build_workflow_dependencies(
        library,
        artwork_client=artwork_client,
        image_client=image_client,
        vision_client=vision_client,
        identity_service=identity_service,
        identity_service_factory=identity_service_factory,
    )
    app.state.character_identity_service = lazy_identity_service

    def workflow() -> ProjectWorkflow:
        return ProjectWorkflow(
            store,
            library,
            get_artwork_service(),
            ContourExtractor(),
            lazy_identity_service,
        )

    def geometry_workflow() -> ProjectWorkflow:
        return ProjectWorkflow(
            store,
            library,
            None,
            ContourExtractor(),
            lazy_identity_service,
        )

    render_project = build_project_renderer(
        library,
        app.state.generation_manager,
        templates,
        store,
    )
    register_project_logistics(
        app,
        store=store,
        generation_manager=app.state.generation_manager,
    )

    @app.get("/", response_class=HTMLResponse, name="home")
    async def home(request: Request):
        character_records, projects = await asyncio.gather(
            run_in_threadpool(library.list),
            run_in_threadpool(store.list),
        )
        return templates.TemplateResponse(
            request=request,
            name="home.html",
            context={
                "title": "ChompSaw Pattern Generator",
                "character_count": len(character_records),
                "projects": projects,
            },
        )

    @app.get("/projects/new", response_class=HTMLResponse, name="new_project")
    async def new_project(request: Request, error: str | None = None):
        characters = await run_in_threadpool(library.list)
        return templates.TemplateResponse(
            request=request,
            name="project_new.html",
            context={
                "title": "New project",
                "characters": characters,
                "error": error,
                "keychain_dimensions": keychain_ui_dimensions(),
                "keychain_limits": keychain_limits(),
            },
        )

    async def create_project(request: Request):
        try:
            submitted = dict(await request.form())
            if str(submitted.get("project_type", "")).casefold() == "standee":
                submitted.setdefault("lock_aspect_ratio", "true")
            project_type, prompt, style, settings = project_inputs(submitted)
            project = await run_in_threadpool(
                store.create,
                project_type,
                prompt,
                style=style,
                settings=settings,
            )
        except (FormValidationError, ProjectStoreError) as exc:
            characters = await run_in_threadpool(library.list)
            return templates.TemplateResponse(
                request=request,
                name="project_new.html",
                context={
                    "title": "New project",
                    "characters": characters,
                    "error": str(exc),
                    "keychain_dimensions": keychain_ui_dimensions(),
                    "keychain_limits": keychain_limits(),
                },
                status_code=422,
            )
        return RedirectResponse(request.url_for("project", project_id=project.id), status_code=303)

    app.add_api_route("/projects/new", create_project, methods=["POST"], name="create_project")
    app.add_api_route("/projects", create_project, methods=["POST"], name="create_project_alias")

    @app.get("/projects/{project_id}", response_class=HTMLResponse, name="project")
    async def project(request: Request, project_id: str):
        try:
            project_record = await run_in_threadpool(store.get, project_id)
            return await render_project(request, project_record)
        except ProjectStoreError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    register_generation_routes(
        app,
        store=store,
        manager=app.state.generation_manager,
        workflow_factory=workflow,
        render_project=render_project,
        error_formatter=_user_error,
    )
    register_project_workflow_routes(
        app,
        store=store,
        manager=app.state.generation_manager,
        workflow_factory=geometry_workflow,
    )

    async def rebuild_project(request: Request, project_id: str):
        lease = None
        try:
            lease = app.state.generation_manager.begin_rebuild(project_id)
            project = await run_in_threadpool(store.get, project_id)
            data = await request.form()
            settings = contour_updates(data, project.settings)
            candidate = replace(project, settings=settings)
            rebuilt = await run_in_threadpool(
                lambda: geometry_workflow().rebuild(candidate)
            )
            return await render_project(request, rebuilt)
        except ProjectNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except DuplicateGenerationJobError:
            try:
                project = await run_in_threadpool(store.get, project_id)
            except ProjectStoreError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            status = app.state.generation_manager.snapshot(project_id).to_dict()
            return await render_project(
                request,
                project,
                "Generation is already in progress; contour rebuild is unavailable.",
                409,
                status,
            )
        except GenerationManagerShutdownError:
            try:
                project = await run_in_threadpool(store.get, project_id)
            except ProjectStoreError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            return await render_project(
                request,
                project,
                "The server is shutting down; contour rebuild is unavailable.",
                503,
            )
        except (FormValidationError, ProjectStoreError, ContourError, GeometryError, VectorExportError) as exc:
            project = await run_in_threadpool(store.get, project_id)
            return await render_project(request, project, _user_error(exc), 422)
        finally:
            if lease is not None:
                lease.release()

    app.add_api_route(
        "/projects/{project_id}/rebuild", rebuild_project, methods=["POST"], name="rebuild_project"
    )
    app.add_api_route(
        "/projects/{project_id}/adjust-contour", rebuild_project, methods=["POST"],
        name="adjust_contour",
    )

    register_character_routes(
        app,
        library=library,
        identity_service=lazy_identity_service,
        templates=templates,
    )

    @app.get("/health", name="health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "chompsaw"}

    return app


def _user_error(error: Exception) -> str:
    if isinstance(error, MalformedProjectError):
        return "Stored project data is invalid or unsafe."
    if isinstance(error, KeyError) and error.args == ("IMAGE_ENDPOINT",):
        return "Azure image generation is not configured (IMAGE_ENDPOINT is missing)."
    if isinstance(error, RuntimeError):
        return "Azure artwork generation failed. Check Azure credentials and configuration."
    if isinstance(
        error,
        (
            FormValidationError,
            PromptResolutionError,
            PromptAssemblyError,
            ArtworkPipelineError,
            CharacterIdentityError,
            WorkflowError,
            ContourError,
            GeometryError,
            VectorExportError,
        ),
    ):
        return _sanitize_user_message(str(error))
    return "Generation failed unexpectedly. Check the server log for details."


def _sanitize_user_message(message: str) -> str:
    return re.sub(r"[\x00-\x1f\x7f]", " ", message).strip()[:500]


app = create_app()
