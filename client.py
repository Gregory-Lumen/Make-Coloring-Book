"""Azure OpenAI image generation, editing, and vision client."""

from __future__ import annotations

import base64
import logging
import os
import time

import requests
from azure.identity import DefaultAzureCredential
from dotenv import load_dotenv
from openai import AzureOpenAI

load_dotenv()

log = logging.getLogger(__name__)

TOKEN_SCOPE = "https://cognitiveservices.azure.com/.default"

MAX_RETRIES = 3
RETRY_BACKOFF = 5


class ImageClient:
    def __init__(
        self,
        endpoint_base: str | None = None,
        deployment: str | None = None,
        api_version: str | None = None,
        edits_api_version: str | None = None,
    ):
        endpoint = endpoint_base or os.environ.get("IMAGE_ENDPOINT")
        if not endpoint:
            raise ValueError(
                "IMAGE_ENDPOINT is required; set it to your Azure AI Foundry endpoint."
            )
        self._endpoint_base = endpoint.rstrip("/")
        self._deployment = deployment or os.environ.get(
            "IMAGE_DEPLOYMENT", "gpt-image-1.5"
        )
        self._api_version = api_version or os.environ.get(
            "IMAGE_API_VERSION", "2024-02-01"
        )
        self._edits_api_version = edits_api_version or os.environ.get(
            "IMAGE_EDITS_API_VERSION", "2025-04-01-preview"
        )
        self._credential = DefaultAzureCredential()

    def _get_token(self) -> str:
        self._token = self._credential.get_token(TOKEN_SCOPE).token
        return self._token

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
        """Call fn() with retries on 429/5xx."""
        for attempt in range(1, MAX_RETRIES + 1):
            resp = fn()
            if resp.status_code == 429 or resp.status_code >= 500:
                wait = RETRY_BACKOFF * attempt
                log.warning(
                    "Attempt %d/%d got %d, retrying in %ds…",
                    attempt, MAX_RETRIES, resp.status_code, wait,
                )
                time.sleep(wait)
                continue
            resp.raise_for_status()
            return resp
        resp.raise_for_status()
        return resp  # unreachable, but keeps type checker happy

    def generate_image(self, prompt: str, size: str = "1024x1024") -> bytes:
        """Text-to-image via /images/generations. Returns raw PNG bytes."""
        token = self._get_token()

        def _call():
            return requests.post(
                self._generations_url(),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {token}",
                },
                json={"prompt": prompt, "n": 1, "size": size, "quality": "high"},
                timeout=180,
            )

        resp = self._retry(_call)
        b64 = resp.json()["data"][0]["b64_json"]
        return base64.b64decode(b64)

    def edit_image(
        self, image_bytes: bytes, prompt: str, size: str = "1024x1024"
    ) -> bytes:
        """Image+text editing via /images/edits. Returns raw PNG bytes."""
        token = self._get_token()

        def _call():
            return requests.post(
                self._edits_url(),
                headers={"Authorization": f"Bearer {token}"},
                data={"prompt": prompt, "n": "1", "size": size, "quality": "high"},
                files={"image": ("reference.png", image_bytes, "image/png")},
                timeout=180,
            )

        resp = self._retry(_call)
        b64 = resp.json()["data"][0]["b64_json"]
        return base64.b64decode(b64)


class VisionClient:
    """Describe images using a vision-capable chat model (e.g. GPT-4o)."""

    def __init__(
        self,
        endpoint_base: str | None = None,
        deployment: str | None = None,
        api_version: str | None = None,
    ):
        self._credential = DefaultAzureCredential()
        self._client = AzureOpenAI(
            azure_endpoint=endpoint_base or os.environ["VISION_ENDPOINT"],
            azure_ad_token_provider=self._token_provider,
            api_version=api_version
            or os.environ.get("VISION_API_VERSION", "2024-12-01-preview"),
        )
        self._deployment = deployment or os.environ.get(
            "VISION_DEPLOYMENT", "gpt-4o"
        )

    def _token_provider(self) -> str:
        return self._credential.get_token(TOKEN_SCOPE).token

    def describe_image(self, image_bytes: bytes, prompt: str) -> str:
        """Send an image + prompt to the vision model, return text response."""
        b64 = base64.b64encode(image_bytes).decode()
        response = self._client.chat.completions.create(
            model=self._deployment,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/png;base64,{b64}"},
                        },
                    ],
                }
            ],
            max_tokens=500,
        )
        return response.choices[0].message.content
