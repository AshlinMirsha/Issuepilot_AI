import json

from pydantic import ValidationError

from app.agents.prompts import TRIAGE_SYSTEM_PROMPT
from app.schemas.triage import TriageResult
from app.services.llm_services import LLMService


class TriageService:

    async def analyze(
        self,
        title: str,
        body: str,
        duplicates: list[dict] | None = None,
        duplicate_detection_status: str = "unavailable",
    ) -> TriageResult:

        if len(title) > 500:
            raise ValueError("Issue title too long")

        if len(body) > 20000:
            raise ValueError("Issue body too long")

        issue_data = json.dumps({
            "title": title,
            "body": body,
            # Bounded evidence is informational and is never parsed from model output.
            "potential_duplicates": (duplicates or [])[:5],
            "duplicate_detection_status": duplicate_detection_status,
        })

        llm = LLMService()

        try:

            response = await llm.generate(
                system_prompt=TRIAGE_SYSTEM_PROMPT,
                user_prompt=issue_data
            )

            return TriageResult.model_validate_json(
                response
            )

        except ValidationError:
            raise RuntimeError(
                "AI returned an invalid triage response"
            ) from None

        finally:
            await llm.close()
