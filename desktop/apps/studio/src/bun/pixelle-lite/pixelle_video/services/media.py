# Copyright (C) 2025 AIDC-AI
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#     http://www.apache.org/licenses/LICENSE-2.0
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""
Media Generation Service - Lite version (placeholder)

ComfyUI workflow-based media generation has been removed.
API provider media (api/ prefixed workflows) is available via core.api_media.
Static templates do not trigger media generation, so this placeholder is
sufficient for the standard pipeline's static path.
"""

from typing import Optional

from loguru import logger


class MediaService:
    """
    Media generation service - placeholder (ComfyUI removed)

    Raises NotImplementedError when called directly. Callers needing
    API-provider media generation should use core.api_media instead.
    """

    def __init__(self, config: dict, core=None):
        """
        Initialize media service placeholder

        Args:
            config: Full application config dict
            core: PixelleVideoCore instance (for accessing api_media)
        """
        self.config = config
        self.core = core

    def list_workflows(self) -> list[dict]:
        """List workflows - returns empty list in lite version."""
        return []

    async def __call__(
        self,
        prompt: str,
        workflow: Optional[str] = None,
        media_type: str = "image",
        output_path: Optional[str] = None,
        **params
    ):
        """
        Generate media - not supported in lite version.

        Raises:
            NotImplementedError: Always, since ComfyUI media generation is removed.
        """
        # Route api/ prefixed workflows to API provider media service
        selected_workflow = workflow or self.config.get("default_workflow")
        if selected_workflow and selected_workflow.startswith("api/"):
            if not self.core or not getattr(self.core, "api_media", None):
                raise RuntimeError("API media service is not initialized")
            return await self.core.api_media(
                prompt=prompt,
                workflow=selected_workflow,
                media_type=media_type,
                output_path=output_path,
                **params
            )

        raise NotImplementedError(
            "ComfyUI media generation is not available in the lite version. "
            "Use API provider media (workflow='api/...') via core.api_media, "
            "or use static templates that do not require media generation."
        )