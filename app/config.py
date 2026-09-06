from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str
    identity_service_url: str = "http://identity:8000"
    bus_url: str = "redis://redis:6379"

    class Config:
        env_file = ".env"


settings = Settings()
