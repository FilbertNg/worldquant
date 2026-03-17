"""
SQLAlchemy ORM models for the WorldQuant AI Agent.

Replaces the original SQLite-based backtest_storage.py from generation_two
with PostgreSQL + pgvector for semantic search capabilities.
"""

from datetime import datetime
from sqlalchemy import (
    Column, Integer, Float, String, Boolean, Text, DateTime, JSON, Enum as SAEnum
)
from sqlalchemy.orm import DeclarativeBase
from pgvector.sqlalchemy import Vector
import enum


# ── Base ──
class Base(DeclarativeBase):
    pass


# ── Enums ──
class WorkflowTag(str, enum.Enum):
    USER_DIRECTED = "UserDirected"
    BLACKBOX = "Blackbox"


# ── Tables ──

class AlphaRecord(Base):
    """
    Stores every alpha that has been simulated, replacing the SQLite
    backtest_results table with additional pgvector and tagging columns.
    """
    __tablename__ = "alpha_records"

    id = Column(Integer, primary_key=True, autoincrement=True)

    # ── Expression ──
    expression = Column(Text, nullable=False)
    expression_embedding = Column(Vector(1536), nullable=True)  # OpenAI ada-002 dim

    # ── Settings snapshot ──
    region = Column(String(16), nullable=False, index=True)
    universe = Column(String(32), nullable=False)
    delay = Column(Integer, default=1)
    neutralization = Column(String(64), default="INDUSTRY")
    decay = Column(Integer, default=0)
    truncation = Column(Float, default=0.08)
    pasteurization = Column(String(8), default="ON")
    unit_handling = Column(String(16), default="VERIFY")
    nan_handling = Column(String(8), default="OFF")
    language = Column(String(16), default="FASTEXPR")
    instrument_type = Column(String(16), default="EQUITY")
    test_period = Column(String(16), default="P5Y0M0D")

    # ── Core metrics ──
    sharpe = Column(Float, default=0.0, index=True)
    fitness = Column(Float, default=0.0, index=True)
    turnover = Column(Float, default=0.0)
    returns = Column(Float, default=0.0)
    drawdown = Column(Float, default=0.0)
    margin = Column(Float, default=0.0)
    long_count = Column(Integer, default=0)
    short_count = Column(Integer, default=0)
    pnl = Column(Float, default=0.0)
    volatility = Column(Float, default=0.0)
    max_drawdown = Column(Float, default=0.0)
    win_rate = Column(Float, default=0.0)
    avg_return = Column(Float, default=0.0)

    # ── Correlation & checks ──
    self_correlation = Column(Float, nullable=True)
    correlations_json = Column(JSON, nullable=True)
    checks_json = Column(JSON, nullable=True)

    # ── Status ──
    success = Column(Boolean, default=False, index=True)
    error_message = Column(Text, default="")
    alpha_id = Column(String(64), default="", index=True)  # WQ platform alpha ID
    submitted = Column(Boolean, default=False)

    # ── Workflow tagging ──
    workflow_tag = Column(SAEnum(WorkflowTag), default=WorkflowTag.USER_DIRECTED, index=True)

    # ── Raw data ──
    raw_api_response = Column(JSON, nullable=True)

    # ── Timestamps ──
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class PromptHistory(Base):
    """
    Stores every user prompt and its embedding for Experience RAG.
    """
    __tablename__ = "prompt_history"

    id = Column(Integer, primary_key=True, autoincrement=True)
    prompt_text = Column(Text, nullable=False)
    prompt_embedding = Column(Vector(1536), nullable=True)
    settings_snapshot = Column(JSON, nullable=True)  # The sim settings used
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class FinancialKnowledge(Base):
    """
    Stores financial theory snippets for Knowledge RAG.
    """
    __tablename__ = "financial_knowledge"

    id = Column(Integer, primary_key=True, autoincrement=True)
    title = Column(String(256), nullable=False)
    content = Column(Text, nullable=False)
    content_embedding = Column(Vector(1536), nullable=True)
    source = Column(String(256), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class DataFieldCache(Base):
    """
    Caches data field metadata fetched from WQ /data-fields API,
    replacing the JSON file caching from generation_two.
    """
    __tablename__ = "data_field_cache"

    id = Column(Integer, primary_key=True, autoincrement=True)
    field_id = Column(String(128), nullable=False, index=True)
    region = Column(String(16), nullable=False, index=True)
    delay = Column(Integer, nullable=False)
    universe = Column(String(32), nullable=False)
    field_type = Column(String(32), nullable=True)
    category = Column(String(64), nullable=True)
    dataset_id = Column(String(64), nullable=True)
    description = Column(Text, nullable=True)
    description_embedding = Column(Vector(1536), nullable=True)
    raw_json = Column(JSON, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow)


class AgentHyperParams(Base):
    """
    Tracks the Self-Optimizer's parameter snapshots over time,
    replacing the in-memory-only history from generation_two's SelfOptimizer.
    """
    __tablename__ = "agent_hyperparams"

    id = Column(Integer, primary_key=True, autoincrement=True)
    exploration_rate = Column(Float, default=0.3)
    temperature = Column(Float, default=0.7)
    mutation_rate = Column(Float, default=0.1)
    success_rate = Column(Float, nullable=True)
    avg_sharpe = Column(Float, nullable=True)
    total_simulations = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)
