from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str
    identity_service_url: str = "http://identity:8000"
    rabbitmq_url: str = "amqp://guest:guest@rabbitmq:5672/"
    event_bus_enabled: bool = True
    CLOUDINARY_CLOUD_NAME: str = ""
    CLOUDINARY_API_KEY: str = ""
    CLOUDINARY_API_SECRET: str = ""
    log_level: str = "INFO"

    class Config:
        env_file = ".env"


settings = Settings()
