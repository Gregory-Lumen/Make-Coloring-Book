"""Revisitable project workflow actions and immutable artwork candidates."""

from __future__ import annotations

import hashlib
from io import BytesIO
from typing import Callable

from fastapi import FastAPI, HTTPException, Request
from PIL import Image
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.responses import RedirectResponse, Response

from contour import ContourError
from geometry_support import GeometryError
from project_store import ProjectNotFoundError, ProjectStore, ProjectStoreError
from vector_export import VectorExportError
from web.forms import FormValidationError, project_inputs
from web.generation_job_models import (
    DuplicateGenerationJobError,
    GenerationManagerShutdownError,
)
from web.generation_jobs import GenerationJobManager
from web.standee_sizing import apply_locked_aspect_ratio
from web.workflow import ProjectWorkflow

MAX_ARTWORK_BYTES = 10 * 1024 * 1024
MAX_ARTWORK_DIMENSION = 8192
MAX_ARTWORK_PIXELS = 25_000_000


def artwork_candidates(
    store: ProjectStore,
    project_id: str,
) -> tuple[dict[str, object], ...]:
    active = store.get(project_id)
    active_digest = (
        hashlib.sha256(store.asset_bytes(project_id, "artwork")).digest()
        if active.assets
        else None
    )
    candidates = []
    seen: set[bytes] = set()
    for record in reversed(store.generation_records(project_id)):
        if "artwork" not in record.assets:
            continue
        artwork = store.generation_asset_bytes(
            project_id,
            record.generation,
            "artwork",
        )
        digest = hashlib.sha256(artwork).digest()
        if digest in seen:
            continue
        seen.add(digest)
        candidates.append(
            {
                "generation": record.generation,
                "created_at": record.updated_at,
                "active": digest == active_digest,
            }
        )
    return tuple(candidates)


def _normalized_png(data: bytes) -> bytes:
    if not data or len(data) > MAX_ARTWORK_BYTES:
        raise FormValidationError("Artwork must be a non-empty image under 10 MB")
    try:
        with Image.open(BytesIO(data)) as source:
            source.load()
            if (
                source.width > MAX_ARTWORK_DIMENSION
                or source.height > MAX_ARTWORK_DIMENSION
                or source.width * source.height > MAX_ARTWORK_PIXELS
            ):
                raise FormValidationError("Artwork dimensions are too large")
            image = source.convert("RGBA")
    except FormValidationError:
        raise
    except Exception as exc:
        raise FormValidationError("Artwork is not a readable image") from exc
    output = BytesIO()
    image.save(output, "PNG")
    return output.getvalue()


def _project_type(project, expected: str):
    if project.project_type != expected:
        raise FormValidationError(
            f"This geometry workflow is only available for {expected} projects"
        )
    return project


def register_project_workflow_routes(
    app: FastAPI,
    *,
    store: ProjectStore,
    manager: GenerationJobManager,
    workflow_factory: Callable[[], ProjectWorkflow],
) -> None:
    def redirect(request: Request, project_id: str, step: int):
        return RedirectResponse(
            f"{request.url_for('project', project_id=project_id)}?step={step}",
            status_code=303,
        )

    async def apply_artwork(
        request: Request,
        project_id: str,
        artwork: bytes,
    ):
        lease = None
        try:
            lease = manager.begin_rebuild(project_id)
            project = await run_in_threadpool(store.get, project_id)
            await run_in_threadpool(
                workflow_factory().use_artwork,
                project,
                artwork,
            )
            return redirect(request, project_id, 3)
        except ProjectNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (DuplicateGenerationJobError, GenerationManagerShutdownError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (
            FormValidationError,
            ProjectStoreError,
            ContourError,
            GeometryError,
            VectorExportError,
        ) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            if lease is not None:
                lease.release()

    @app.post("/projects/{project_id}/artwork/upload", name="upload_project_artwork")
    async def upload_project_artwork(request: Request, project_id: str):
        form = await request.form()
        upload = form.get("artwork")
        if not isinstance(upload, UploadFile):
            raise HTTPException(status_code=422, detail="Choose an artwork image")
        try:
            data = await upload.read(MAX_ARTWORK_BYTES + 1)
        finally:
            await upload.close()
        try:
            artwork = await run_in_threadpool(_normalized_png, data)
        except FormValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return await apply_artwork(
            request,
            project_id,
            artwork,
        )

    @app.post("/projects/{project_id}/artwork/reuse", name="reuse_project_artwork")
    async def reuse_project_artwork(request: Request, project_id: str):
        source_id = str((await request.form()).get("source_project_id", ""))
        try:
            source = await run_in_threadpool(store.get, source_id)
            if not source.assets:
                raise FormValidationError(
                    "The selected source project has no artwork"
                )
            artwork = await run_in_threadpool(
                store.asset_bytes,
                source.id,
                "artwork",
            )
        except ProjectNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (FormValidationError, ProjectStoreError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return await apply_artwork(request, project_id, artwork)

    @app.get(
        "/projects/{project_id}/artwork-candidates/{generation}.png",
        name="project_artwork_candidate",
    )
    async def project_artwork_candidate(project_id: str, generation: int):
        try:
            content = await run_in_threadpool(
                store.generation_asset_bytes,
                project_id,
                generation,
                "artwork",
            )
        except ProjectStoreError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return Response(content, media_type="image/png")

    @app.post(
        "/projects/{project_id}/artwork-candidates/{generation}/select",
        name="select_project_artwork_candidate",
    )
    async def select_project_artwork_candidate(
        request: Request,
        project_id: str,
        generation: int,
    ):
        try:
            artwork = await run_in_threadpool(
                store.generation_asset_bytes,
                project_id,
                generation,
                "artwork",
            )
        except ProjectStoreError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return await apply_artwork(request, project_id, artwork)

    async def update_geometry(
        request: Request,
        project_id: str,
        expected_type: str,
    ):
        lease = None
        try:
            lease = manager.begin_rebuild(project_id)
            project = _project_type(
                await run_in_threadpool(store.get, project_id),
                expected_type,
            )
            if not project.assets:
                raise FormValidationError("Choose artwork before setting geometry")
            submitted = dict(await request.form())
            if expected_type == "standee":
                contour = await run_in_threadpool(store.contour, project_id)
                apply_locked_aspect_ratio(
                    submitted,
                    contour.subject_aspect_ratio,
                )
            _, _, _, settings = project_inputs(
                {
                    "project_type": expected_type,
                    "prompt": project.prompt,
                    "style": project.style,
                    **project.settings,
                    **submitted,
                }
            )
            candidate = await run_in_threadpool(
                store.save_inputs,
                project.id,
                settings=settings,
            )
            await run_in_threadpool(workflow_factory().rebuild, candidate)
            return redirect(request, project_id, 4)
        except ProjectNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (DuplicateGenerationJobError, GenerationManagerShutdownError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (
            FormValidationError,
            ProjectStoreError,
            ContourError,
            GeometryError,
            VectorExportError,
        ) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            if lease is not None:
                lease.release()

    @app.post(
        "/projects/{project_id}/keychain-geometry",
        name="update_keychain_geometry",
    )
    async def update_keychain_geometry(request: Request, project_id: str):
        return await update_geometry(request, project_id, "keychain")

    @app.post(
        "/projects/{project_id}/standee-geometry",
        name="update_standee_geometry",
    )
    async def update_standee_geometry(request: Request, project_id: str):
        return await update_geometry(request, project_id, "standee")
