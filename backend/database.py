"""
Async SQLAlchemy engine and session factory for PostgreSQL + pgvector.
"""

from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from backend.config import settings

engine = create_async_engine(settings.database_url, echo=False, pool_size=10, max_overflow=20)
async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def get_db() -> AsyncSession:  # noqa: F821 – used by FastAPI Depends()
    async with async_session() as session:
        yield session
