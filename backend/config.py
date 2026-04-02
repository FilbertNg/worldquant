"""
Backend configuration loaded from environment variables.
"""

from pydantic_settings import BaseSettings
from typing import Optional


class Settings(BaseSettings):
    # ── Database ──
    database_url: str = "postgresql+asyncpg://wquser:wqpass@db:5432/wqbrain"

    # ── WorldQuant BRAIN ──
    wq_username: str = ""
    wq_password: str = ""

    # ── LLM ──
    openrouter_api_key: str = ""
    llm_model: str = "nvidia/nemotron-3-super-120b-a12b:free"
    api_base: str = "https://openrouter.ai/api/v1"

    # ── Embedding ──
    embedding_model: str = "openai/text-embedding-ada-002"
    embedding_api_key: str = ""
    embedding_base: str = "https://openrouter.ai/api/v1"

    # ── Agent defaults ──
    default_region: str = "USA"
    default_universe: str = "TOP3000"
    default_delay: int = 1

    # ── Blackbox ──
    blackbox_batch_size: int = 5
    blackbox_interval_seconds: int = 120

    # ── LangChain ──
    langchain_tracing: Optional[str] = None
    langchain_endpoint: Optional[str] = None
    langchain_api_key: Optional[str] = None
    langchain_project: Optional[str] = None

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


settings = Settings()
