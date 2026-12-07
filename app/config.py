from pydantic import SecretStr, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    NVIDIA_API_KEY: SecretStr = Field(min_length=1)
    NVIDIA_MODEL: str = Field(min_length=1)

    GROQ_API_KEY: SecretStr = Field(min_length=1)
    GROQ_MODEL: str = Field(min_length=1)

    GITHUB_TOKEN: SecretStr | None = None

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        hide_input_in_errors=True
    )


settings = Settings()