from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "agentflow"
    db_user: str = "agentflow"
    db_password: str = "change_me"

    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_password: str = "change_me"

    llm_provider: str = "openai_compatible"
    llm_base_url: str | None = None
    llm_api_key: str | None = None
    llm_model: str | None = None


settings = Settings()
