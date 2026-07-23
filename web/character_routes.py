"""HTTP routes for creating, importing, and repairing reusable identities."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse
from starlette.responses import RedirectResponse

from character_identity import (
    DEFAULT_IDENTITY_STYLE,
    CharacterIdentityError,
    invoke_materializer,
)
from character_library import CharacterLibrary, CharacterLibraryError
from generation_progress import normalize_message, safe_character_name
from starlette.concurrency import run_in_threadpool


def register_character_routes(
    app: FastAPI,
    *,
    library: CharacterLibrary,
    identity_service: object,
    templates: Any,
) -> None:
    async def characters_page(
        request: Request, error: str | None = None, status: int = 200
    ) -> HTMLResponse:
        characters = await run_in_threadpool(library.list)
        return templates.TemplateResponse(
            request=request,
            name="characters.html",
            context={
                "title": "Character library",
                "characters": characters,
                "error": error,
            },
            status_code=status,
        )

    def materialize(record: object) -> object:
        try:
            result = invoke_materializer(
                identity_service,
                record,
                DEFAULT_IDENTITY_STYLE,
            )
        except CharacterIdentityError:
            raise
        except Exception as exc:
            name = getattr(record, "name", "character")
            raise CharacterIdentityError.from_exception(name, exc) from exc
        if (
            not getattr(result, "is_complete", False)
            or getattr(result, "id", None) != getattr(record, "id", None)
        ):
            name = getattr(record, "name", "character")
            raise CharacterIdentityError(
                name,
                "materialization returned an incomplete or different record",
            )
        return result

    def create_and_materialize(
        name: str,
        description: str,
        reference_path: str,
        enriched_description: str,
    ) -> object:
        record = library.create(
            name,
            description,
            reference_path=reference_path.strip() or None,
            enriched_description=enriched_description.strip() or None,
        )
        return materialize(record)

    def import_and_materialize(
        source_dir: str, description: str, name: str
    ) -> object:
        record = library.import_existing(
            source_dir,
            description=description,
            name=name.strip() or None,
        )
        return materialize(record)

    def repair_and_materialize(identifier: str) -> object:
        return materialize(library.get(identifier))

    @app.get("/characters", response_class=HTMLResponse, name="characters")
    async def characters(request: Request, error: str | None = None):
        return await characters_page(request, error)

    @app.post("/characters", response_class=HTMLResponse, name="create_character")
    async def create_character(
        request: Request,
        name: str = Form(...),
        description: str = Form(...),
        reference_path: str = Form(""),
        enriched_description: str = Form(""),
    ):
        try:
            await run_in_threadpool(
                create_and_materialize,
                name,
                description,
                reference_path,
                enriched_description,
            )
        except CharacterLibraryError as exc:
            return await characters_page(request, _safe_error(exc), 422)
        return RedirectResponse(request.url_for("characters"), status_code=303)

    @app.post("/characters/import", response_class=HTMLResponse, name="import_character")
    async def import_character(
        request: Request,
        source_dir: str = Form(...),
        description: str = Form(...),
        name: str = Form(""),
    ):
        try:
            await run_in_threadpool(
                import_and_materialize,
                source_dir,
                description,
                name,
            )
        except CharacterLibraryError as exc:
            return await characters_page(request, _safe_error(exc), 422)
        return RedirectResponse(request.url_for("characters"), status_code=303)

    async def repair_character(request: Request, identifier: str):
        try:
            await run_in_threadpool(repair_and_materialize, identifier)
        except CharacterLibraryError as exc:
            return await characters_page(request, _safe_error(exc), 422)
        return RedirectResponse(request.url_for("characters"), status_code=303)

    app.add_api_route(
        "/characters/{identifier}/identity",
        repair_character,
        methods=["POST"],
        name="repair_character_identity",
    )
    app.add_api_route(
        "/characters/{identifier}/repair",
        repair_character,
        methods=["POST"],
        name="repair_character",
    )
    app.add_api_route(
        "/characters/{identifier}/generate-identity",
        repair_character,
        methods=["POST"],
        name="generate_character_identity",
    )


def _safe_error(error: CharacterLibraryError) -> str:
    if isinstance(error, CharacterIdentityError):
        name = safe_character_name(error.name)
        reason = normalize_message(
            error.reason,
            "identity materialization failed; check server log",
        )
        return f"Character '{name}' {reason}"
    return normalize_message(str(error), "Character operation failed.")
