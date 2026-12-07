import logging

from openai import (
    AsyncOpenAI,
    APIConnectionError,
    APITimeoutError,
    APIStatusError
)

from app.config import settings


logger = logging.getLogger(__name__)


class LLMService:

    def __init__(self):

        if not settings.NVIDIA_API_KEY:
            raise RuntimeError("AI service is not configured")

        # Primary AI provider
        self.nvidia = AsyncOpenAI(
            api_key=settings.NVIDIA_API_KEY.get_secret_value(),
            base_url="https://integrate.api.nvidia.com/v1",
            timeout=settings.REQUEST_TIMEOUT,
            max_retries=0
        )

        # Optional fallback provider
        self.groq = None

        if settings.GROQ_API_KEY and settings.GROQ_MODEL:

            self.groq = AsyncOpenAI(
                api_key=settings.GROQ_API_KEY.get_secret_value(),
                base_url="https://api.groq.com/openai/v1",
                timeout=settings.REQUEST_TIMEOUT,
                max_retries=0
            )

    async def generate(
        self,
        system_prompt: str,
        user_prompt: str
    ) -> str:

        # Limit input size
        if len(system_prompt) + len(user_prompt) > 30000:
            raise ValueError("Input exceeds allowed size")

        messages = [
            {
                "role": "system",
                "content": system_prompt
            },
            {
                "role": "user",
                "content": user_prompt
            }
        ]

        try:

            return await self._generate_response(
                self.nvidia,
                settings.NVIDIA_MODEL,
                messages
            )

        except (APIConnectionError, APITimeoutError):

            logger.warning("Primary AI provider unavailable")

        except APIStatusError as exc:

            if exc.status_code not in {
                408, 429, 500, 502, 503, 504
            }:
                raise RuntimeError(
                    "Primary AI provider request failed"
                ) from None

            logger.warning("Primary AI provider temporarily failed")

        # Fallback provider
        if self.groq is None:
            raise RuntimeError("AI service unavailable")

        try:

            return await self._generate_response(
                self.groq,
                settings.GROQ_MODEL,
                messages
            )

        except (
            APIConnectionError,
            APITimeoutError,
            APIStatusError
        ):
            raise RuntimeError(
                "Fallback AI provider unavailable"
            ) from None

    async def _generate_response(
        self,
        client,
        model,
        messages
    ) -> str:

        response = await client.chat.completions.create(
            model=model,
            messages=messages,
            temperature=0.2,
            max_tokens=4096
        )

        if not response.choices:
            raise RuntimeError("Empty AI response")

        content = response.choices[0].message.content

        if not content or not content.strip():
            raise RuntimeError("Invalid AI response")

        return content.strip()

    async def close(self):

        await self.nvidia.close()

        if self.groq is not None:
            await self.groq.close()
