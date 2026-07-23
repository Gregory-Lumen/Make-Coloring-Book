"""Saved-project deletion and combined-print routes."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from starlette.concurrency import run_in_threadpool
from starlette.responses import RedirectResponse, Response

from layout import layout_projects
from pdf_export import export_layout_pdf
from project_store import ProjectNotFoundError, ProjectStore, ProjectStoreError
from web.workflow_steps import build_project_geometry


def _combined_pdf(store: ProjectStore, project_ids: list[str]) -> bytes:
    projects = []
    for project_id in project_ids:
        record = store.get(project_id)
        if not record.assets:
            raise ProjectStoreError(
                f"Project '{project_id}' has no printable generation"
            )
        geometry = build_project_geometry(
            record.project_type,
            record.settings,
            store.contour(project_id),
        )
        label = f"{record.project_type.title()} {project_id[:8]}"
        projects.append(
            (label, geometry, store.asset_bytes(project_id, "artwork"))
        )
    return export_layout_pdf(layout_projects(projects), annotations=False)


def register_project_logistics(
    app: FastAPI,
    *,
    store: ProjectStore,
    generation_manager: object,
) -> None:
    @app.post("/projects/{project_id}/delete", name="delete_project")
    async def delete_project(project_id: str):
        if generation_manager.snapshot(project_id).to_dict()["active"]:
            raise HTTPException(
                status_code=409,
                detail="A project cannot be deleted while generation is active",
            )
        try:
            await run_in_threadpool(store.delete, project_id)
        except ProjectNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ProjectStoreError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return RedirectResponse("/", status_code=303)

    @app.post("/projects/combined.pdf", name="combined_project_pdf")
    async def combined_project_pdf(request: Request):
        form = await request.form()
        project_ids = list(dict.fromkeys(form.getlist("project_ids")))
        if not project_ids:
            raise HTTPException(
                status_code=422,
                detail="Select at least one generated project to print",
            )
        try:
            pdf = await run_in_threadpool(_combined_pdf, store, project_ids)
        except ProjectNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ProjectStoreError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return Response(
            pdf,
            media_type="application/pdf",
            headers={
                "Content-Disposition": 'attachment; filename="combined-projects.pdf"'
            },
        )
