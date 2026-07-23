"""Lazy production and test dependency wiring for the web workflow."""

from __future__ import annotations

from inspect import Parameter, signature
from typing import Any

from artwork import ArtworkService
from character_identity import (
    CharacterIdentityService,
    LazyCharacterIdentityService,
)


class _LazyImageClient:
    def __init__(self, factory: Any) -> None:
        self._factory = factory

    def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes:
        return self._factory().generate_image(prompt, size=size)


class _LazyVisionClient:
    def __init__(self, factory: Any) -> None:
        self._factory = factory

    def describe_image(self, image_bytes: bytes, prompt: str) -> str:
        return self._factory().describe_image(image_bytes, prompt)


def build_workflow_dependencies(
    library: Any,
    *,
    artwork_client: Any | None = None,
    image_client: Any | None = None,
    vision_client: Any | None = None,
    identity_service: Any | None = None,
    identity_service_factory: Any | None = None,
) -> tuple[Any, LazyCharacterIdentityService]:
    """Return cached factories while keeping Azure construction lazy."""

    if (
        identity_service_factory is None
        and identity_service is not None
        and callable(identity_service)
        and not hasattr(identity_service, "materialize")
    ):
        identity_service_factory = identity_service
        identity_service = None
    shared_image_client = image_client
    shared_vision_client = vision_client
    artwork_service: Any | None = None
    built_identity_service: Any | None = identity_service

    def get_image_client() -> Any:
        nonlocal shared_image_client
        if shared_image_client is None:
            from client import ImageClient

            if artwork_client is not None and hasattr(artwork_client, "generate_image"):
                shared_image_client = artwork_client
            else:
                shared_image_client = ImageClient(
                    background="transparent",
                    output_format="png",
                )
        return shared_image_client

    def get_vision_client() -> Any:
        nonlocal shared_vision_client
        if shared_vision_client is None:
            from client import VisionClient

            shared_vision_client = VisionClient()
        return shared_vision_client

    def get_artwork_service() -> Any:
        nonlocal artwork_service
        if artwork_service is None:
            service = artwork_client
            if service is None:
                service = ArtworkService(get_image_client(), library.reference_bytes)
            elif not hasattr(service, "generate"):
                service = ArtworkService(service, library.reference_bytes)
            artwork_service = service
        return artwork_service

    def get_identity_service() -> Any:
        nonlocal built_identity_service
        if built_identity_service is None:
            if identity_service_factory is not None:
                built_identity_service = _call_factory(
                    identity_service_factory,
                    library,
                )
            else:
                built_identity_service = CharacterIdentityService(
                    library,
                    _LazyImageClient(get_image_client),
                    _LazyVisionClient(get_vision_client),
                )
        return built_identity_service

    return get_artwork_service, LazyCharacterIdentityService(get_identity_service)


def _call_factory(factory: Any, library: Any) -> Any:
    try:
        parameters = signature(factory).parameters.values()
    except (TypeError, ValueError):
        parameters = ()
    accepts_argument = any(
        parameter.kind
        in (Parameter.POSITIONAL_ONLY, Parameter.POSITIONAL_OR_KEYWORD, Parameter.VAR_POSITIONAL)
        for parameter in parameters
    )
    return factory(library) if accepts_argument else factory()
