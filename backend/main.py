"""
FastAPI application entry point.

Exposes REST + WebSocket endpoints for:
  - Running alpha generation (user-directed workflow)
  - Managing the Blackbox loop
  - Querying stored alpha records
  - Real-time simulation progress via WebSocket
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Depends, HTTPException, WebSocket, WebSocketDisconnect, UploadFile, File, Form
from pydantic import BaseModel
import fitz  # PyMuPDF
import requests
from bs4 import BeautifulSoup
from langchain_text_splitters import RecursiveCharacterTextSplitter
from backend.embeddings import generate_embedding
from backend.models import Base, AlphaRecord, WorkflowTag, FinancialKnowledge
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, text

from backend.config import settings as app_settings
from backend.database import engine, get_db
from backend.database import engine, get_db
from backend.schemas import (
    RunAlphaRequest, AlphaResultResponse, BlackboxStatusResponse,
    SimulationSettingsSchema, WorkflowMode,
)
from backend.orchestrator import agent_graph, AgentState
from backend.blackbox import blackbox_runner
from backend.brain_client import BrainClient

logger = logging.getLogger(__name__)

# ── Singleton BRAIN client ──
brain_client = BrainClient()


# ── Lifespan ──

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: create tables, authenticate with WQ
    async with engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
    logger.info("✅ Database tables ensured")

    if app_settings.wq_username and app_settings.wq_password:
        await brain_client.authenticate(
            app_settings.wq_username, app_settings.wq_password
        )

    yield

    # Shutdown
    blackbox_runner.stop()
    await brain_client.close()


# ── App ──

app = FastAPI(
    title="WorldQuant AI Agent",
    description="Autonomous Alpha Mining System",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,  # Wildcard origins cannot have allow_credentials=True in fetch
    allow_methods=["*"],
    allow_headers=["*"],
)


# ─────────────────────────────────────────────
# REST Endpoints
# ─────────────────────────────────────────────

@app.post("/api/run", response_model=list[AlphaResultResponse])
async def run_alpha(request: RunAlphaRequest, db: AsyncSession = Depends(get_db)):
    """
    Kick off the user-directed alpha generation pipeline.
    Runs the full LangGraph agent graph and persists results.
    """
    initial_state: AgentState = {
        "prompt": request.prompt,
        "settings": request.settings.model_dump(),
        "workflow_tag": request.workflow.value,
        "num_ideas": request.num_ideas,
    }

    final_state = await agent_graph.ainvoke(initial_state)

    # Persist results
    responses: list[AlphaResultResponse] = []
    for alpha in final_state.get("successful_alphas", []) + final_state.get("failed_alphas", []):
        record = AlphaRecord(
            expression=alpha.get("expression", ""),
            region=request.settings.region,
            universe=request.settings.universe,
            sharpe=alpha.get("sharpe", 0.0),
            fitness=alpha.get("fitness", 0.0),
            turnover=alpha.get("turnover", 0.0),
            returns=alpha.get("returns", 0.0),
            drawdown=alpha.get("drawdown", 0.0),
            margin=alpha.get("margin", 0.0),
            success=alpha.get("status") == "Successful",
            error_message=alpha.get("error_message", ""),
            alpha_id=alpha.get("alpha_id", ""),
            raw_api_response=alpha.get("raw_data"),
            checks_json=alpha.get("checks"),
            workflow_tag=(
                WorkflowTag.BLACKBOX
                if request.workflow == WorkflowMode.BLACKBOX
                else WorkflowTag.USER_DIRECTED
            ),
        )
        db.add(record)
        await db.flush()

        responses.append(AlphaResultResponse(
            id=record.id,
            expression=record.expression,
            region=record.region,
            sharpe=record.sharpe,
            fitness=record.fitness,
            turnover=record.turnover,
            returns=record.returns,
            drawdown=record.drawdown,
            margin=record.margin,
            success=record.success,
            error_message=record.error_message,
            alpha_id=record.alpha_id,
            workflow_tag=record.workflow_tag.value,
            submitted=record.submitted,
        ))

    await db.commit()
    return responses


@app.get("/api/alphas", response_model=list[AlphaResultResponse])
async def list_alphas(
    workflow: str | None = None,
    success_only: bool = False,
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
):
    """Query stored alpha records with optional filters."""
    q = select(AlphaRecord).order_by(AlphaRecord.created_at.desc()).limit(limit)
    if workflow:
        q = q.where(AlphaRecord.workflow_tag == workflow)
    if success_only:
        q = q.where(AlphaRecord.success == True)  # noqa: E712

    result = await db.execute(q)
    records = result.scalars().all()

    return [
        AlphaResultResponse(
            id=r.id,
            expression=r.expression,
            region=r.region,
            sharpe=r.sharpe,
            fitness=r.fitness,
            turnover=r.turnover,
            returns=r.returns,
            drawdown=r.drawdown,
            margin=r.margin,
            success=r.success,
            error_message=r.error_message or "",
            alpha_id=r.alpha_id or "",
            workflow_tag=r.workflow_tag.value if r.workflow_tag else "UserDirected",
            submitted=r.submitted or False,
        )
        for r in records
    ]


@app.get("/api/stats")
async def get_stats(db: AsyncSession = Depends(get_db)):
    """Dashboard statistics."""
    total = (await db.execute(select(func.count(AlphaRecord.id)))).scalar() or 0
    successful = (
        await db.execute(
            select(func.count(AlphaRecord.id)).where(AlphaRecord.success == True)  # noqa
        )
    ).scalar() or 0
    blackbox_count = (
        await db.execute(
            select(func.count(AlphaRecord.id)).where(
                AlphaRecord.workflow_tag == WorkflowTag.BLACKBOX
            )
        )
    ).scalar() or 0

    return {
        "total_alphas": total,
        "successful_alphas": successful,
        "blackbox_alphas": blackbox_count,
        "success_rate": successful / total if total else 0.0,
    }


# ── Knowledge RAG Ingestion ──

class URLRequest(BaseModel):
    url: str

@app.post("/api/knowledge/upload-pdf")
async def upload_pdf(file: UploadFile = File(...), title: str = Form(None), db: AsyncSession = Depends(get_db)):
    """Upload a PDF, extract text, chunk, embed, and store for Knowledge RAG."""
    if not file.filename.endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")
        
    doc_title = title or file.filename
    content = await file.read()
    
    # Extract text
    text = ""
    try:
        pdf_doc = fitz.open(stream=content, filetype="pdf")
        for page in pdf_doc:
            text += page.get_text() + "\n"
    except Exception as e:
        logger.error(f"Failed to read PDF: {e}")
        raise HTTPException(status_code=500, detail="Failed to parse PDF.")
        
    if not text.strip():
        raise HTTPException(status_code=400, detail="No extractable text found in PDF.")
        
    # Chunk and embed
    splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=200)
    chunks = splitter.split_text(text)
    
    count = 0
    for chunk in chunks:
        emb = await generate_embedding(chunk)
        record = FinancialKnowledge(
            title=doc_title,
            content=chunk,
            content_embedding=emb,
            source=file.filename
        )
        db.add(record)
        count += 1
        
    await db.commit()
    logger.info(f"Ingested PDF '{doc_title}' into {count} chunks.")
    return {"message": "Success", "title": doc_title, "chunks_ingested": count}

@app.post("/api/knowledge/add-url")
async def add_url(request: URLRequest, db: AsyncSession = Depends(get_db)):
    """Scrape a URL, extract text, chunk, embed, and store for Knowledge RAG."""
    url = request.url
    try:
        # Avoid blocking Event Loop with sync requests if slow, but safe enough for background/admin use.
        req = requests.get(url, timeout=10)
        req.raise_for_status()
    except Exception as e:
        logger.error(f"Failed to fetch URL {url}: {e}")
        raise HTTPException(status_code=400, detail=f"Failed to fetch URL: {e}")
        
    soup = BeautifulSoup(req.text, 'html.parser')
    
    # Clean up: remove scripts, styles, etc.
    for script in soup(["script", "style", "nav", "header", "footer"]):
        script.decompose()
        
    text = soup.get_text(separator=' ', strip=True)
    if not text:
        raise HTTPException(status_code=400, detail="No readable text found at URL.")
        
    doc_title = soup.title.string.strip() if soup.title and soup.title.string else url
    
    # Chunk and embed
    splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=200)
    chunks = splitter.split_text(text)
    
    count = 0
    for chunk in chunks:
        emb = await generate_embedding(chunk)
        record = FinancialKnowledge(
            title=doc_title,
            content=chunk,
            content_embedding=emb,
            source=url
        )
        db.add(record)
        count += 1
        
    await db.commit()
    logger.info(f"Ingested URL '{url}' into {count} chunks.")
    return {"message": "Success", "title": doc_title, "chunks_ingested": count}


# ── Blackbox control ──

@app.post("/api/blackbox/start")
async def start_blackbox():
    """Start the Blackbox mining loop."""
    await blackbox_runner.start()
    return {"message": "Blackbox started"}


@app.post("/api/blackbox/stop")
async def stop_blackbox():
    """Stop the Blackbox mining loop."""
    blackbox_runner.stop()
    return {"message": "Blackbox stopped"}


@app.get("/api/blackbox/status", response_model=BlackboxStatusResponse)
async def blackbox_status():
    """Get current Blackbox loop status."""
    return blackbox_runner.status()


# ── Simulation settings metadata ──

@app.get("/api/settings/options")
async def get_settings_options():
    """
    Return all possible values for each simulation setting,
    including the 'AI_AUTO' option.
    """
    from generation_two.core.region_config import (
        REGION_UNIVERSES, REGION_NEUTRALIZATIONS,
    )

    return {
        "language": ["FASTEXPR", "AI_AUTO"],
        "instrument_type": ["EQUITY", "AI_AUTO"],
        "region": ["USA", "EUR", "ASI", "CHN", "GLB", "IND"],
        "universe": {
            region: universes + ["AI_AUTO"]
            for region, universes in REGION_UNIVERSES.items()
        },
        "delay": ["0", "1", "AI_AUTO"],
        "neutralization": {
            region: neutralizations + ["AI_AUTO"]
            for region, neutralizations in REGION_NEUTRALIZATIONS.items()
        },
        "decay": ["0", "1", "2", "3", "4", "5", "6", "8", "10", "12", "AI_AUTO"],
        "truncation": ["0.01", "0.05", "0.08", "0.10", "AI_AUTO"],
        "pasteurization": ["ON", "OFF", "AI_AUTO"],
        "unit_handling": ["VERIFY", "OFF", "AI_AUTO"],
        "nan_handling": ["ON", "OFF", "AI_AUTO"],
        "test_period_years": ["1", "2", "3", "5", "AI_AUTO"],
        "test_period_months": ["0", "3", "6", "AI_AUTO"],
    }


# ── WebSocket for real-time updates ──

@app.websocket("/ws/progress")
async def websocket_progress(ws: WebSocket):
    """
    Stream real-time simulation progress to connected frontends.
    """
    await ws.accept()
    try:
        while True:
            # In production: read from a shared queue populated by
            # the simulation/monitor nodes.
            await ws.send_json({
                "type": "heartbeat",
                "blackbox": blackbox_runner.status(),
            })
            await asyncio.sleep(5)
    except WebSocketDisconnect:
        logger.info("WebSocket client disconnected")


import asyncio  # noqa: E402 – needed for ws sleep
