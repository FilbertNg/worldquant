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
from sqlalchemy import select, func, text, delete

from backend.config import settings as app_settings
from backend.database import engine, get_db
from backend.schemas import (
    RunAlphaRequest, AlphaResultResponse, BlackboxStatusResponse,
    SimulationSettingsSchema, WorkflowMode, SyncAlphasRequest,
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
        
        # Fallback checker: Delete alphas with empty or NaN alpha_id
        await conn.execute(text("DELETE FROM alpha_records WHERE alpha_id = '' OR alpha_id = 'NaN' OR alpha_id IS NULL"))
        # Fallback checker: Delete duplicate alpha_ids, keeping the first one inserted
        await conn.execute(text('''
            DELETE FROM alpha_records
            WHERE id IN (
                SELECT id
                FROM (
                    SELECT id,
                    ROW_NUMBER() OVER( PARTITION BY alpha_id ORDER BY id ASC ) as row_num
                    FROM alpha_records
                    WHERE alpha_id IS NOT NULL AND alpha_id != ''
                ) t
                WHERE t.row_num > 1
            )
        '''))
    logger.info("✅ Database tables ensured and fallback checker cleanup complete")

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
# Helpers
# ─────────────────────────────────────────────

def extract_comprehensive_details(raw: dict | None) -> dict:
    """
    Extract settings, IS/OS summary, and alpha tag from the raw WQ API response.
    Returns a dict with keys: settings_detail, is_summary, os_summary, alpha_tag.
    """
    result = {
        "settings_detail": None,
        "is_summary": None,
        "os_summary": None,
        "alpha_tag": None,
    }
    if not raw:
        return result

    # ── Settings detail ──
    settings = raw.get("settings")
    if settings:
        result["settings_detail"] = settings

    # ── IS Summary (Train period) ──
    is_data = raw.get("is")
    if is_data:
        result["is_summary"] = {
            "sharpe": is_data.get("sharpe"),
            "turnover": is_data.get("turnover"),
            "fitness": is_data.get("fitness"),
            "returns": is_data.get("returns"),
            "drawdown": is_data.get("drawdown"),
            "margin": is_data.get("margin"),
            "long_count": is_data.get("longCount"),
            "short_count": is_data.get("shortCount"),
            "pnl": is_data.get("pnl"),
            "yearly": is_data.get("yearly", []),
        }

    # ── OS Summary (Test period) ──
    os_data = raw.get("os")
    if os_data:
        result["os_summary"] = {
            "sharpe": os_data.get("sharpe"),
            "turnover": os_data.get("turnover"),
            "fitness": os_data.get("fitness"),
            "returns": os_data.get("returns"),
            "drawdown": os_data.get("drawdown"),
            "margin": os_data.get("margin"),
            "long_count": os_data.get("longCount"),
            "short_count": os_data.get("shortCount"),
            "pnl": os_data.get("pnl"),
            "yearly": os_data.get("yearly", []),
        }

    # ── Alpha tag (grade / status) ──
    # WQ API may return grade, color, or status at different paths
    tag = raw.get("grade")
    if not tag:
        tag = raw.get("color")
    if not tag:
        # Try to derive from is checks
        is_checks = raw.get("is", {}).get("checks", []) if raw.get("is") else []
        if is_checks:
            failed = [c for c in is_checks if c.get("result") == "FAIL"]
            if len(failed) == 0:
                tag = "Good"
            elif len(failed) <= 2:
                tag = "Average"
            else:
                tag = "Needs Improvement"

    result["alpha_tag"] = tag
    return result


def build_alpha_response(r) -> AlphaResultResponse:
    """Build an AlphaResultResponse from an AlphaRecord ORM object."""
    details = extract_comprehensive_details(r.raw_api_response)
    return AlphaResultResponse(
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
        settings_detail=details["settings_detail"],
        is_summary=details["is_summary"],
        os_summary=details["os_summary"],
        alpha_tag=details["alpha_tag"],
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
    
    alpha_ids = []
    for alpha in final_state.get("successful_alphas", []) + final_state.get("failed_alphas", []):
        if alpha.get("alpha_id"):
            alpha_ids.append(alpha.get("alpha_id"))

    if alpha_ids:
        # Since reflection_node handled DB insertion, just fetch them back to return to the user
        result = await db.execute(
            select(AlphaRecord).where(AlphaRecord.alpha_id.in_(alpha_ids))
        )
        records = result.scalars().all()
        for r in records:
            responses.append(build_alpha_response(r))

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

    return [build_alpha_response(r) for r in records]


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


# ── Delete Alpha ──

@app.delete("/api/alphas/{record_id}")
async def delete_alpha(record_id: int, db: AsyncSession = Depends(get_db)):
    """Delete a specific alpha record by its database ID."""
    result = await db.execute(select(AlphaRecord).where(AlphaRecord.id == record_id))
    record = result.scalars().first()
    if not record:
        raise HTTPException(status_code=404, detail="Alpha record not found")
    await db.delete(record)
    await db.commit()
    return {"message": f"Alpha record {record_id} deleted"}


@app.delete("/api/alphas/by-alpha-id/{alpha_id}")
async def delete_alpha_by_alpha_id(alpha_id: str, db: AsyncSession = Depends(get_db)):
    """Delete a specific alpha record by its WorldQuant alpha_id."""
    result = await db.execute(select(AlphaRecord).where(AlphaRecord.alpha_id == alpha_id))
    record = result.scalars().first()
    if not record:
        raise HTTPException(status_code=404, detail=f"Alpha with alpha_id '{alpha_id}' not found")
    await db.delete(record)
    await db.commit()
    return {"message": f"Alpha '{alpha_id}' deleted"}


# ── Sync User Alphas ──

@app.post("/api/alphas/sync")
async def sync_user_alphas(request: SyncAlphasRequest, db: AsyncSession = Depends(get_db)):
    """
    Authenticate with a user's WQ credentials, fetch all their alphas,
    retrieve details for each, and store them in the DB.
    """
    client = BrainClient()
    auth_ok = await client.authenticate(request.username, request.password)
    if not auth_ok:
        await client.close()
        raise HTTPException(status_code=401, detail="WorldQuant authentication failed")

    try:
        # Fetch list of user's alphas
        alphas_list = await client.fetch_user_alphas(limit=200)
        if not alphas_list:
            await client.close()
            return {"message": "No alphas found for this account", "synced": 0}

        synced_count = 0
        skipped_count = 0

        for alpha_summary in alphas_list:
            alpha_id = alpha_summary.get("id", "")
            if not alpha_id or alpha_id == "NaN":
                continue

            # Fallback for failed alphas during sync
            status = alpha_summary.get("status", "")
            if status in ("ERROR", "FAILED"):
                continue

            # Check if already in DB
            existing = await db.execute(
                select(AlphaRecord).where(AlphaRecord.alpha_id == alpha_id)
            )
            if existing.scalars().first():
                skipped_count += 1
                continue

            # Fetch full details
            details = await client.get_alpha_details(alpha_id)
            raw_data = details if details else alpha_summary

            # Extract fields from details or summary
            settings = raw_data.get("settings", {})
            is_data = raw_data.get("is", {})

            record = AlphaRecord(
                expression=raw_data.get("regular", raw_data.get("expression", alpha_summary.get("regular", ""))),
                region=settings.get("region", "USA"),
                universe=settings.get("universe", "TOP3000"),
                delay=settings.get("delay", 1),
                neutralization=settings.get("neutralization", "INDUSTRY"),
                decay=settings.get("decay", 0),
                truncation=settings.get("truncation", 0.08),
                pasteurization=settings.get("pasteurization", "ON"),
                unit_handling=settings.get("unitHandling", "VERIFY"),
                nan_handling=settings.get("nanHandling", "OFF"),
                language=settings.get("language", "FASTEXPR"),
                instrument_type=settings.get("instrumentType", "EQUITY"),
                sharpe=is_data.get("sharpe", 0.0) or 0.0,
                fitness=is_data.get("fitness", 0.0) or 0.0,
                turnover=is_data.get("turnover", 0.0) or 0.0,
                returns=is_data.get("returns", 0.0) or 0.0,
                drawdown=is_data.get("drawdown", 0.0) or 0.0,
                margin=is_data.get("margin", 0.0) or 0.0,
                long_count=is_data.get("longCount", 0) or 0,
                short_count=is_data.get("shortCount", 0) or 0,
                success=True,
                alpha_id=alpha_id,
                submitted=alpha_summary.get("status") == "SUBMITTED" or alpha_summary.get("dateSubmitted") is not None,
                raw_api_response=raw_data,
                workflow_tag=WorkflowTag.USER_DIRECTED,
            )
            db.add(record)
            synced_count += 1

        await db.commit()
        await client.close()

        return {
            "message": "Sync complete",
            "synced": synced_count,
            "skipped": skipped_count,
            "total_fetched": len(alphas_list),
        }

    except Exception as e:
        await client.close()
        logger.error(f"Sync error: {e}")
        raise HTTPException(status_code=500, detail=f"Sync failed: {str(e)}")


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
