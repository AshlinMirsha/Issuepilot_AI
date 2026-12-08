from pydantic import BaseModel, ConfigDict, Field


class FixRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    prompt: str = Field(min_length=3, max_length=4000)


class FixResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    message: str = Field(min_length=1, max_length=4000)
    job_id: str | None = None
    pull_request_url: str | None = None


class FixJobStatusResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    message: str = Field(min_length=1, max_length=4000)
    job_id: str | None = None
    pull_request_url: str | None = None
