"""Lazy image backends used by the Friendship Dance image pipeline.

The fixture backend is deliberately abstract: its output is useful for tests
of caching and layout, but is not presented as an approved dance illustration.
"""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
import hashlib
import os
from typing import Any, Callable, Protocol, runtime_checkable

from PIL import Image, ImageDraw

from .dimensions import FIGURE_HEIGHT_PX, FIGURE_WIDTH_PX

CANONICAL_SIZE = f"{FIGURE_WIDTH_PX}x{FIGURE_HEIGHT_PX}"
DEFAULT_DEPLOYMENT = "gpt-image-1.5"
DEFAULT_GENERATION_API_VERSION = "2024-02-01"
DEFAULT_EDITS_API_VERSION = "2025-04-01-preview"


@dataclass(frozen=True)
class BackendIdentity:
    """Stable provenance used when constructing cache keys."""

    provider: str
    deployment: str
    model: str = ""
    api_version: str = ""
    fixture: bool = False
    endpoint_fingerprint: str = ""
    edits_api_version: str = ""

    @property
    def cache_id(self) -> str:
        value = "|".join(
            (self.provider, self.deployment, self.model, self.api_version,
             "fixture" if self.fixture else "service",
             self.endpoint_fingerprint, self.edits_api_version)
        )
        return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]

    @property
    def name(self) -> str:
        return self.deployment


class DanceBackendError(RuntimeError):
    """A backend failure with a machine-readable operation and code."""

    def __init__(
        self, message: str, *, code: str = "backend-error",
        operation: str = "unknown", details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.operation = operation
        self.details = dict(details or {})


class BackendConfigurationError(DanceBackendError):
    def __init__(self, message: str, **details: Any) -> None:
        super().__init__(message, code="configuration-error",
                         operation="configure", details=details)


@runtime_checkable
class DanceImageBackend(Protocol):
    """The two operations required by the image layer."""

    @property
    def identity(self) -> BackendIdentity:
        ...

    def generate_image(self, prompt: str, size: str = CANONICAL_SIZE) -> bytes:
        ...

    def edit_image(
        self, reference_png: bytes, prompt: str, size: str = CANONICAL_SIZE
    ) -> bytes:
        ...


class LazyAzureImageBackend:
    """An Azure ``client.ImageClient`` adapter that is constructed on demand."""

    def __init__(
        self,
        factory: Callable[[], Any] | None = None,
        *,
        deployment: str | None = None,
        api_version: str | None = None,
        edits_api_version: str | None = None,
    ) -> None:
        self._factory = factory or self._default_factory
        self._client: Any | None = None
        endpoint = os.environ.get("IMAGE_ENDPOINT", "")
        endpoint_fingerprint = hashlib.sha256(endpoint.encode("utf-8")).hexdigest()[:16]
        edit_version = edits_api_version or os.environ.get(
            "IMAGE_EDITS_API_VERSION", DEFAULT_EDITS_API_VERSION
        )
        self._identity = BackendIdentity(
            "azure-ai-foundry",
            deployment or os.environ.get("IMAGE_DEPLOYMENT", DEFAULT_DEPLOYMENT),
            deployment or os.environ.get("IMAGE_DEPLOYMENT", DEFAULT_DEPLOYMENT),
            api_version
            or os.environ.get("IMAGE_API_VERSION", DEFAULT_GENERATION_API_VERSION),
            False, endpoint_fingerprint, edit_version,
        )
        self._edits_api_version = edit_version

    @property
    def identity(self) -> BackendIdentity:
        return self._identity

    @property
    def deployment(self) -> str:
        return self._identity.deployment

    def _default_factory(self) -> Any:
        # Importing client imports Azure SDKs; cache hits must never reach here.
        from client import ImageClient

        return ImageClient(
            deployment=self._identity.deployment,
            api_version=self._identity.api_version,
            edits_api_version=self._edits_api_version,
        )

    def _get_client(self) -> Any:
        if self._client is None:
            try:
                self._client = self._factory()
            except (ImportError, OSError, RuntimeError, ValueError) as error:
                raise BackendConfigurationError(
                    "unable to construct the Azure image client",
                    provider=self._identity.provider,
                ) from error
        return self._client

    def generate_image(self, prompt: str, size: str = CANONICAL_SIZE) -> bytes:
        # There is intentionally no retry or alternate prompt here.
        return self._get_client().generate_image(prompt, size=size)

    def edit_image(
        self, reference_png: bytes, prompt: str, size: str = CANONICAL_SIZE
    ) -> bytes:
        # In particular, an edit failure is not converted into generation.
        return self._get_client().edit_image(reference_png, prompt, size=size)


class FixtureDanceBackend:
    """Offline deterministic black/white geometry, never a real dance asset."""

    identity = BackendIdentity("fixture", "fixture", "fixture", "offline-v1", True)
    deployment = "fixture"

    @staticmethod
    def _size(size: str) -> tuple[int, int]:
        if size != CANONICAL_SIZE:
            raise DanceBackendError(
                f"fixture backend only supports {CANONICAL_SIZE}",
                code="unsupported-size", operation="size", details={"size": size},
            )
        return FIGURE_WIDTH_PX, FIGURE_HEIGHT_PX

    @staticmethod
    def _png(seed: bytes, *, edit: bool) -> bytes:
        width, height = FIGURE_WIDTH_PX, FIGURE_HEIGHT_PX
        image = Image.new("1", (width, height), 1)
        draw = ImageDraw.Draw(image)
        digest = hashlib.sha256(seed).digest()
        cx = 512 + (digest[0] - 128) // 4
        cy = 650 + (digest[1] - 128) // 3
        radius = 120 + digest[2] % 100
        draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius), fill=0)
        draw.line((cx, cy + radius, cx - 100, 1190), fill=0, width=34)
        draw.line((cx, cy + radius, cx + 100, 1190), fill=0, width=34)
        arm = 250 + digest[3] % 180
        draw.line((cx, cy + 120, cx - arm, cy + 300), fill=0, width=30)
        draw.line((cx, cy + 120, cx + arm, cy + 300), fill=0, width=30)
        if edit:
            offset = digest[4] % 90
            draw.arc((260 + offset, 1040, 760 + offset, 1430), 180, 360,
                     fill=0, width=24)
        output = BytesIO()
        image.save(output, format="PNG", optimize=False, compress_level=9)
        return output.getvalue()

    def generate_image(self, prompt: str, size: str = CANONICAL_SIZE) -> bytes:
        self._size(size)
        return self._png(("generate|" + prompt).encode("utf-8"), edit=False)

    def edit_image(
        self, reference_png: bytes, prompt: str, size: str = CANONICAL_SIZE
    ) -> bytes:
        self._size(size)
        if not isinstance(reference_png, bytes):
            raise DanceBackendError(
                "fixture edit reference must be PNG bytes",
                code="invalid-reference", operation="edit",
            )
        try:
            with Image.open(BytesIO(reference_png)) as image:
                image.verify()
        except (OSError, SyntaxError) as error:
            raise DanceBackendError(
                "fixture edit reference is not readable PNG",
                code="invalid-reference", operation="edit",
            ) from error
        return self._png(
            b"edit|" + hashlib.sha256(reference_png).digest() + b"|" +
            prompt.encode("utf-8"), edit=True
        )


LazyImageBackend = LazyAzureImageBackend
LazyImageClient = LazyAzureImageBackend
AzureImageBackend = LazyAzureImageBackend
FixtureBackend = FixtureDanceBackend
ImageBackend = DanceImageBackend
BackendError = DanceBackendError
