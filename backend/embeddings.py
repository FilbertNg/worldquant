"""
Embedding utility for pgvector.

Generates 1536-dim embeddings via OpenAI's text-embedding-ada-002
(through OpenRouter) for storing into pgvector Vector(1536) columns.
Used by:
  - Experience RAG (embed user prompts → PromptHistory.prompt_embedding)
  - Knowledge RAG (embed financial theory → FinancialKnowledge.content_embedding)
  - Data-Field RAG (embed data-field descriptions → DataFieldCache.description_embedding)
  - AlphaRecord (embed expressions → AlphaRecord.expression_embedding)
"""

import logging
from typing import Optional

from openai import AsyncOpenAI
from backend.config import settings
from langsmith import traceable

logger = logging.getLogger(__name__)

# Use OpenRouter as the provider (as per implementation plan – OpenRouter for LLM)
_client: Optional[AsyncOpenAI] = None


def _get_client() -> AsyncOpenAI:
    global _client
    if _client is None:
        _client = AsyncOpenAI(
            base_url="https://openrouter.ai/api/v1",
            api_key=settings.openrouter_api_key,
        )
    return _client


@traceable(run_type="embedding")
async def generate_embedding(text: str) -> list[float]:
    """
    Generate a 1536-dim embedding vector for the given text.

    Returns:
        List of floats (length 1536) suitable for pgvector Vector(1536).
    """
    try:
        client = _get_client()
        response = await client.embeddings.create(
            model="openai/text-embedding-ada-002",
            input=text,
        )
        return response.data[0].embedding
    except Exception as e:
        logger.error(f"Embedding generation failed: {e}")
        # Return zero vector as fallback (won't match anything, but won't crash)
        return [0.0] * 1536


@traceable(run_type="embedding")
async def generate_embeddings_batch(texts: list[str]) -> list[list[float]]:
    """
    Batch embedding generation for multiple texts.
    """
    try:
        client = _get_client()
        response = await client.embeddings.create(
            model="openai/text-embedding-ada-002",
            input=texts,
        )
        return [d.embedding for d in response.data]
    except Exception as e:
        logger.error(f"Batch embedding generation failed: {e}")
        return [[0.0] * 1536 for _ in texts]
