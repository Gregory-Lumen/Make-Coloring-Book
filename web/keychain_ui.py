"""Keychain dimension data shared by the form templates and HTTP API."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException

from geometry import (
    MAX_KEYCHAIN_HOLE_DIAMETER_MM,
    MAX_KEYCHAIN_MM,
    MAX_KEYCHAIN_SAFE_WEB_MM,
    keychain_finished_dimensions,
)
from geometry_support import GeometryError


def keychain_limits() -> dict[str, float]:
    return {
        "artwork": MAX_KEYCHAIN_MM,
        "hole": MAX_KEYCHAIN_HOLE_DIAMETER_MM,
        "web": MAX_KEYCHAIN_SAFE_WEB_MM,
    }


def keychain_ui_dimensions(
    width_mm: float = 50,
    height_mm: float = 50,
    hole_diameter_mm: float = 6,
    safe_web_mm: float = 2,
) -> dict[str, float]:
    finished_width, finished_height = keychain_finished_dimensions(
        width_mm,
        height_mm,
        hole_diameter_mm,
        safe_web_mm,
    )
    return {
        "width": finished_width,
        "height": finished_height,
        "extension": finished_height - height_mm,
    }


def register_keychain_dimension_route(app: FastAPI) -> None:
    @app.get("/api/keychain-dimensions", name="keychain_dimensions")
    async def keychain_dimensions(
        width_mm: float,
        height_mm: float,
        hole_diameter_mm: float = 6.0,
        safe_web_mm: float = 2.0,
    ) -> dict[str, float]:
        try:
            finished_width, finished_height = keychain_finished_dimensions(
                width_mm,
                height_mm,
                hole_diameter_mm,
                safe_web_mm,
            )
            return {
                "finished_width_mm": finished_width,
                "finished_height_mm": finished_height,
                "tab_extension_mm": finished_height - height_mm,
            }
        except GeometryError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
