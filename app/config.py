from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    NVIDIA_API_KEY: SecretStr | None = None
    NVIDIA_MODEL: str = "nvidia/llama-3.1-nemotron-70b-instruct"

    GROQ_API_KEY: SecretStr | None = None
    GROQ_MODEL: str | None = None

    GITHUB_MCP_URL: SecretStr | None = None
    GITHUB_TOKEN_ENCRYPTION_KEY: SecretStr | None = None
    GOOGLE_CLIENT_ID: str | None = None
    GOOGLE_CLIENT_SECRET: SecretStr | None = None
    GOOGLE_REDIRECT_URI: str | None = None
    SESSION_SECRET: SecretStr | None = None
    ACCOUNT_DATABASE_URL: SecretStr | None = None
    WORKSPACE_DATABASE_URL: SecretStr | None = None
    SUPABASE_URL: str | None = Field(default=None, validation_alias=AliasChoices("SUPABASE_URL", "VITE_SUPABASE_URL"))
    SUPABASE_PUBLISHABLE_KEY: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("SUPABASE_PUBLISHABLE_KEY", "VITE_SUPABASE_PUBLISHABLE_KEY"),
    )
    SUPABASE_SECRET_KEY: SecretStr | None = None
    APP_BASE_URL: str | None = None
    APP_NAME: str = "IssuePilot AI"
    APP_ENV: str = "production"
    REQUEST_TIMEOUT: float = Field(default=20.0, gt=0, le=120)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True
    )


settings = Settings()
