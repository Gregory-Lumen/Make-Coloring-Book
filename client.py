"""Azure OpenAI image generation, editing, and vision clients."""

from __future__ import annotations

import base64
import logging
import os
import time
from typing import Any

import requests
from azure.identity import DefaultAzureCredential
from dotenv import load_dotenv
from openai import AzureOpenAI

load_dotenv()

log = logging.getLogger(__name__)
TOKEN_SCOPE = "https://cognitiveservices.azure.com/.default"
DEFAULT_IMAGE_API_VERSION = "2024-02-01"
DEFAULT_IMAGE_EDITS_API_VERSION = "2025-04-01-preview"
DEFAULT_VISION_API_VERSION = "2024-12-01-preview"
MAX_RETRIES = 3
RETRY_BACKOFF = 5


class ImageClient:
    """Small Azure image boundary with explicit PNG/background configuration."""

    def __init__(
        self,
        endpoint_base: str | None = None,
        deployment: str | None = None,
        api_version: str | None = None,
        edits_api_version: str | None = None,
        *,
        credential: Any | None = None,
        http_client: Any | None = None,
        output_format: str | None = None,
        background: str | None = None,
        timeout: int = 180,
    ):
        self._endpoint_base = (
            endpoint_base or os.environ["IMAGE_ENDPOINT"]
        ).rstrip("/")
        self._deployment = deployment or os.environ.get("IMAGE_DEPLOYMENT", "gpt-image-1.5")
        self._api_version = (
            api_version
            or os.environ.get("IMAGE_API_VERSION")
            or DEFAULT_IMAGE_API_VERSION
        )
        self._edits_api_version = (
            edits_api_version
            or os.environ.get("IMAGE_EDITS_API_VERSION")
            or DEFAULT_IMAGE_EDITS_API_VERSION
        )
        self._output_format = self._validate_output_format(
            output_format or os.environ.get("IMAGE_OUTPUT_FORMAT", "png")
        )
        self._background = self._validate_background(
            background or os.environ.get("IMAGE_BACKGROUND", "transparent")
        )
        self._credential = credential or DefaultAzureCredential()
        self._http_client = http_client or requests
        self._timeout = timeout

    @staticmethod
    def _validate_output_format(value: str) -> str:
        if value.casefold() != "png":
            raise ValueError("Only PNG output is supported; set IMAGE_OUTPUT_FORMAT=png")
        return "png"

    @staticmethod
    def _validate_background(value: str) -> str:
        if value not in {"transparent", "opaque", "auto"}:
            raise ValueError("IMAGE_BACKGROUND must be transparent, opaque, or auto")
        return value

    def _get_token(self) -> str:
        return self._credential.get_token(TOKEN_SCOPE).token

    def _generations_url(self) -> str:
        return (
            f"{self._endpoint_base}/openai/deployments/{self._deployment}"
            f"/images/generations?api-version={self._api_version}"
        )

    def _edits_url(self) -> str:
        return (
            f"{self._endpoint_base}/openai/deployments/{self._deployment}"
            f"/images/edits?api-version={self._edits_api_version}"
        )

    def _retry(self, fn):
        """Preserve the existing CLI's bounded handling of transient responses."""
        for attempt in range(1, MAX_RETRIES + 1):
            response = fn()
            if response.status_code == 429 or response.status_code >= 500:
                wait = RETRY_BACKOFF * attempt
                log.warning(
                    "Attempt %d/%d got %d, retrying in %ds",
                    attempt,
                    MAX_RETRIES,
                    response.status_code,
                    wait,
                )
                time.sleep(wait)
                continue
            response.raise_for_status()
            return response
        response.raise_for_status()
        return response

    def _request_options(
        self, background: str | None, output_format: str | None
    ) -> tuple[str, str]:
        return (
            self._validate_background(background or self._background),
            self._validate_output_format(output_format or self._output_format),
        )

    def generate_image(
        self,
        prompt: str,
        size: str = "1024x1024",
        *,
        background: str | None = None,
        output_format: str | None = None,
    ) -> bytes:
        """Generate one PNG through Azure's generations endpoint."""
        token = self._get_token()
        selected_background, selected_format = self._request_options(
            background, output_format
        )

        response = self._retry(
            lambda: self._http_client.post(
                self._generations_url(),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {token}",
                },
                json={
                    "prompt": prompt,
                    "n": 1,
                    "size": size,
                    "quality": "high",
                    "background": selected_background,
                    "output_format": selected_format,
                },
                timeout=self._timeout,
            )
        )
        return self._decode_response(response)

    def edit_image(
        self,
        image_bytes: bytes,
        prompt: str,
        size: str = "1024x1024",
        *,
        background: str | None = None,
        output_format: str | None = None,
    ) -> bytes:
        """Edit one PNG through Azure's single-image edits endpoint."""
        token = self._get_token()
        selected_background, selected_format = self._request_options(
            background, output_format
        )
        response = self._retry(
            lambda: self._http_client.post(
                self._edits_url(),
                headers={"Authorization": f"Bearer {token}"},
                data={
                    "prompt": prompt,
                    "n": "1",
                    "size": size,
                    "quality": "high",
                    "background": selected_background,
                    "output_format": selected_format,
                },
                files={"image": ("reference.png", image_bytes, "image/png")},
                timeout=self._timeout,
            )
        )
        return self._decode_response(response)

    @staticmethod
    def _decode_response(response: Any) -> bytes:
        try:
            encoded = response.json()["data"][0]["b64_json"]
            if not isinstance(encoded, str) or not encoded:
                raise ValueError("missing base64 image")
            return base64.b64decode(encoded, validate=True)
        except Exception as exc:
            raise RuntimeError("Azure image response did not contain a valid PNG") from exc


class VisionClient:
    """Describe images using a vision-capable chat model (for enriched mode)."""

    def __init__(
        self,
        endpoint_base: str | None = None,
        deployment: str | None = None,
        api_version: str | None = None,
        *,
        credential: Any | None = None,
        openai_client: Any | None = None,
    ):
        self._credential = credential or DefaultAzureCredential()
        self._client = openai_client or AzureOpenAI(
            azure_endpoint=endpoint_base or os.environ["VISION_ENDPOINT"],
            azure_ad_token_provider=self._token_provider,
            api_version=(
                api_version
                or os.environ.get("VISION_API_VERSION")
                or DEFAULT_VISION_API_VERSION
            ),
        )
        self._deployment = deployment or os.environ.get("VISION_DEPLOYMENT", "gpt-4o")

    def _token_provider(self) -> str:
        return self._credential.get_token(TOKEN_SCOPE).token

    def describe_image(self, image_bytes: bytes, prompt: str) -> str:
        """Send an image and prompt to the vision model and return its text."""
        encoded = base64.b64encode(image_bytes).decode()
        response = self._client.chat.completions.create(
            model=self._deployment,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/png;base64,{encoded}"},
                        },
                    ],
                }
            ],
            max_tokens=500,
        )
        content = response.choices[0].message.content
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("Vision response did not contain a description")
        return content.strip()


AzureImageClient = ImageClient
