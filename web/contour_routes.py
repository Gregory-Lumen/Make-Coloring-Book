"""Contour-preview request validation and route registration."""

from __future__ import annotations

import warnings
from io import BytesIO
from typing import Callable

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from PIL import Image
from starlette.concurrency import run_in_threadpool

from contour import ContourError, ContourExtractor


def register_contour_route(
    app: FastAPI,
    *,
    extractor_factory: Callable[[], ContourExtractor],
    max_upload_bytes: int,
    max_dimension: int,
    max_pixels: int,
) -> None:
    @app.post("/api/contour-preview", name="contour_preview")
    async def contour_preview(
        request: Request,
        image: UploadFile = File(...),
        isolation_mode: str | None = Form(None),
        simplify_tolerance: float | None = Form(None),
        padding: float | None = Form(None),
    ) -> dict[str, object]:
        try:
            form = await request.form()
            supplied_mode = form["isolation_mode"] if "isolation_mode" in form else isolation_mode
            supplied_simplify = (
                float(form["simplify_tolerance"])
                if "simplify_tolerance" in form
                else simplify_tolerance
            )
            supplied_padding = float(form["padding"]) if "padding" in form else padding
            image_bytes = await read_contour_upload(
                request,
                image,
                max_upload_bytes=max_upload_bytes,
                max_dimension=max_dimension,
                max_pixels=max_pixels,
            )
            result = await run_in_threadpool(
                extractor_factory().extract,
                image_bytes,
                isolation_mode=supplied_mode,
                simplify_tolerance=supplied_simplify,
                padding=supplied_padding,
            )
        except (ContourError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return result.to_dict()


async def read_contour_upload(
    request: Request,
    image: UploadFile,
    *,
    max_upload_bytes: int,
    max_dimension: int,
    max_pixels: int,
) -> bytes:
    """Bound multipart input and validate image dimensions before decoding pixels."""
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > max_upload_bytes + 256 * 1024:
                raise HTTPException(status_code=413, detail="Contour image upload is too large.")
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid upload length.") from None

    data = await image.read(max_upload_bytes + 1)
    if len(data) > max_upload_bytes:
        raise HTTPException(status_code=413, detail="Contour image upload is too large.")
    await run_in_threadpool(
        _validate_image,
        data,
        max_dimension,
        max_pixels,
    )
    return data


def _validate_image(data: bytes, max_dimension: int, max_pixels: int) -> None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as decoded:
                width, height = decoded.size
                if width > max_dimension or height > max_dimension:
                    raise HTTPException(
                        status_code=422,
                        detail="Contour image dimensions are too large.",
                    )
                if width * height > max_pixels:
                    raise HTTPException(
                        status_code=422,
                        detail="Contour image has too many pixels.",
                    )
                decoded.verify()
    except HTTPException:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise HTTPException(
            status_code=422,
            detail="Contour image has too many pixels.",
        ) from exc
    except Exception:
        return
