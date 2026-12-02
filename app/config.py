from pydantic_settings import BaseSettings
from functools import lru_cache

class Settings(BaseSettings):
    database_url: str= "sqlite:///./shortener.db"

    app_name: str = "URL Shortener"
    debug: bool= False

    short_code_length: int= 6
    base_url: str = "http://localhost:8000"

    class Config:
        env_file = ".env"
        case_sensitive = False

@lru_cache
def get_settings() -> Settings:
    return Settings()
