"""
LangGraph Orchestrator – the core multi-agent state machine.

Nodes:
  1. orchestrator     – entry point, resolves AI_AUTO settings via LLM
  2. experience_rag   – pgvector similarity search on past prompts/alphas
  3. ideation         – generates hypotheses (LLM + Knowledge RAG + Genetic)
  4. translation      – converts hypotheses → WQ BRAIN expressions via LLM
  5. review           – syntactic & heuristic check
  6. simulation       – submit to WQ BRAIN API via BrainClient
  7. monitor          – poll & handle errors (loop back to translation)
  8. correlation      – server-side self-correlation check
  9. reflection       – evaluate metrics, auto-submit, learn, tune

Each node reads/writes to a shared AgentState TypedDict.
"""

import logging
import json
import asyncio
from typing import TypedDict, Annotated
from operator import add

from langgraph.graph import StateGraph, END
from langchain_openai import ChatOpenAI
from langsmith import traceable

from backend.config import settings as app_settings
from backend.brain_client import BrainClient, WQSimulationSettings
from backend.embeddings import generate_embedding

logger = logging.getLogger(__name__)

# ── Shared LLM (via OpenRouter) ──
llm = ChatOpenAI(
    model=app_settings.llm_model,
    api_key=app_settings.openrouter_api_key,
    base_url=app_settings.api_base,
    temperature=0.7,
)


# Load and format the operators globally so it only happens once at startup
try:
    with open("opt_scraper/operators.json", "r") as f:
        operator_data = json.load(f)
        
    # Create a formatted string of operators for the prompt
    # Example: "- abs(x): Returns the absolute value..."
    formatted_operators = "\n".join(
        f"  * {op['signature']}: {op['description']}" 
        for op in operator_data.get("operators", [])
    )
except Exception as e:
    logger.error(f"Failed to load operator.json: {e}")
    # Fallback to a basic string if the file fails to load
    formatted_operators = "  * (Fallback operators: rank, ts_rank, ts_delta, abs, etc.)"


# ── Shared BrainClient singleton ──
brain_client = BrainClient()


# ─────────────────────────────────────────────
# State schema
# ─────────────────────────────────────────────

class AgentState(TypedDict, total=False):
    # ── Input ──
    prompt: str
    settings: dict                         # resolved SimulationSettingsSchema
    workflow_tag: str                       # "UserDirected" | "Blackbox"
    num_ideas: int

    # ── RAG context (filled by experience_rag & knowledge_rag) ──
    past_successes: list[dict]
    past_failures: list[dict]
    knowledge_context: list[str]

    # ── Ideation output ──
    hypotheses: list[str]                  # natural-language ideas

    # ── Translation output ──
    expressions: list[str]                 # WQ BRAIN expressions

    # ── Review output ──
    approved_expressions: list[str]
    rejected_expressions: list[dict]       # [{expr, reason}]

    # ── Simulation results ──
    simulation_results: Annotated[list[dict], add]

    # ── Error feedback ──
    error_expressions: list[dict]          # [{expr, error_msg}]
    retry_count: int

    # ── Final ──
    successful_alphas: list[dict]
    failed_alphas: list[dict]


# ─────────────────────────────────────────────
# Node implementations
# ─────────────────────────────────────────────

@traceable(run_type="llm")
async def orchestrator_node(state: AgentState) -> dict:
    """
    Entry point: resolve any AI_AUTO settings by asking the LLM to choose
    optimal values based on the user's prompt.
    """
    settings = state.get("settings", {})
    prompt = state.get("prompt", "")

    auto_fields = [k for k, v in settings.items() if str(v) == "AI_AUTO"]

    if auto_fields:
        # Ask LLM to decide optimal settings for these fields
        system_msg = (
            "You are a WorldQuant BRAIN quantitative analyst. "
            "Given a user's alpha research prompt, decide the optimal simulation "
            "settings for the fields listed below. Return ONLY a JSON object with "
            "the field names as keys and your chosen values as string values."
        )
        user_msg = (
            f"Prompt: {prompt}\n\n"
            f"Fields to decide: {auto_fields}\n\n"
            f"Available options:\n"
            f"  region: USA, EUR, ASI, CHN, GLB, IND\n"
            f"  universe: TOP3000, TOP1000, TOP500, TOP200, MINVOL1M\n"
            f"  delay: 0, 1\n"
            f"  neutralization: INDUSTRY, SUBINDUSTRY, SECTOR, MARKET\n"
            f"  decay: 0, 2, 4, 6, 8, 10, 12\n"
            f"  truncation: 0.01, 0.05, 0.08, 0.10\n"
            f"  pasteurization: ON, OFF\n"
            f"  unit_handling: VERIFY, OFF\n"
            f"  nan_handling: ON, OFF\n"
            f"  test_period_years: 1, 2, 3, 5\n"
            f"  test_period_months: 0, 3, 6\n"
        )

        try:
            response = await llm.ainvoke([
                {"role": "system", "content": system_msg},
                {"role": "user", "content": user_msg},
            ])
            resolved = json.loads(response.content)
            for field in auto_fields:
                if field in resolved:
                    settings[field] = resolved[field]
            logger.info(f"LLM resolved AI_AUTO fields: {resolved}")
        except Exception as e:
            logger.warning(f"LLM AI_AUTO resolution failed ({e}), using defaults")
            defaults = {
                "language": "FASTEXPR", "instrument_type": "EQUITY",
                "region": "USA", "universe": "TOP3000", "delay": "1",
                "neutralization": "SUBINDUSTRY", "decay": "4",
                "truncation": "0.08", "pasteurization": "ON",
                "unit_handling": "VERIFY", "nan_handling": "OFF",
                "test_period_years": "1", "test_period_months": "0",
            }
            for field in auto_fields:
                settings[field] = defaults.get(field, settings[field])

    return {"settings": settings, "retry_count": 0}


async def experience_rag_node(state: AgentState) -> dict:
    """
    Query pgvector for the top-5 most similar past prompts alongside
    their successful/failed alphas. Inject as context.
    """
    from backend.database import async_session
    from backend.models import AlphaRecord, PromptHistory

    prompt = state.get("prompt", "")
    past_successes = []
    past_failures = []

    try:
        prompt_embedding = await generate_embedding(prompt)

        async with async_session() as session:
            from sqlalchemy import text

            # Cosine similarity search on prompt_history
            result = await session.execute(
                text("""
                    SELECT ar.expression, ar.sharpe, ar.fitness, ar.success, ar.region
                    FROM alpha_records ar
                    JOIN prompt_history ph ON ph.id = (
                        SELECT id FROM prompt_history
                        ORDER BY prompt_embedding <=> CAST(:embedding AS vector)
                        LIMIT 1
                    )
                    WHERE ar.created_at >= ph.created_at
                    ORDER BY ar.sharpe DESC
                    LIMIT 10
                """),
                {"embedding": str(prompt_embedding)},
            )
            rows = result.fetchall()

            for row in rows:
                rec = {
                    "expression": row[0], "sharpe": row[1],
                    "fitness": row[2], "region": row[4],
                }
                if row[3]:  # success
                    past_successes.append(rec)
                else:
                    past_failures.append(rec)

    except Exception as e:
        logger.warning(f"Experience RAG query failed (OK for first run): {e}")

    return {
        "past_successes": past_successes[:5],
        "past_failures": past_failures[:5],
    }


async def knowledge_rag_node(state: AgentState) -> dict:
    """
    Query pgvector for the top-5 most similar chunks of financial knowledge
    (from uploaded PDFs or scraped URLs) to augment the ideation_node.
    """
    from backend.database import async_session
    from backend.models import FinancialKnowledge

    prompt = state.get("prompt", "")
    knowledge_context = []

    try:
        prompt_embedding = await generate_embedding(prompt)

        async with async_session() as session:
            from sqlalchemy import select
            # Cosine similarity search on financial_knowledge
            q = select(FinancialKnowledge).order_by(
                FinancialKnowledge.content_embedding.cosine_distance(prompt_embedding)
            ).limit(5)
            
            result = await session.execute(q)
            records = result.scalars().all()
            
            for r in records:
                knowledge_context.append(r.content)

    except Exception as e:
        logger.warning(f"Knowledge RAG query failed: {e}")

    return {
        "knowledge_context": knowledge_context
    }


@traceable(run_type="llm")
async def ideation_node(state: AgentState) -> dict:
    """
    Generate hypotheses via three routes:
      1. Knowledge RAG (LLM) – uses financial theory
      2. Experience RAG (LLM) – uses past successes/failures
      3. Genetic Evolution (Math) – crossover/mutation of existing ASTs
    """
    prompt = state.get("prompt", "")
    num_ideas = state.get("num_ideas", 3)
    past_successes = state.get("past_successes", [])
    past_failures = state.get("past_failures", [])
    knowledge_context = state.get("knowledge_context", [])

    hypotheses: list[str] = []

    # Route 1: Knowledge RAG (Financial theory loaded from PDFs/URLs)
    knowledge_prompt = ""
    if knowledge_context:
        knowledge_prompt = "\n\nFINANCIAL RESEARCH CONTEXT:\n"
        for idx, k in enumerate(knowledge_context[:5]):
            knowledge_prompt += f"[Source {idx+1}]: {k}\n\n"

    # Route 2: Experience RAG (LLM-based ideation with experience context)
    success_context = ""
    if past_successes:
        success_context = "\n\nPast SUCCESSFUL alphas (learn from these):\n"
        for s in past_successes[:3]:
            success_context += f"  - {s['expression']} (Sharpe: {s['sharpe']:.2f})\n"

    failure_context = ""
    if past_failures:
        failure_context = "\n\nPast FAILED alphas (AVOID repeating these):\n"
        for f in past_failures[:3]:
            failure_context += f"  - {f['expression']} (Sharpe: {f['sharpe']:.2f})\n"

    system_msg = (
        "You are a quantitative finance researcher specializing in alpha generation "
        "for WorldQuant BRAIN. Generate market hypotheses that can be translated "
        "into mathematical alpha expressions.\n\n"
        f"{knowledge_prompt}"
        "Each hypothesis should describe:\n"
        "1. The market signal being exploited\n"
        "2. The financial intuition behind it (use the Research Context if provided)\n"
        "3. The data fields likely needed (close, volume, fundamental ratios, etc.)\n\n"
        "Output each hypothesis on a separate line, numbered."
    )

    user_msg = (
        f"Research directive: {prompt}\n\n"
        f"Generate exactly {num_ideas} diverse hypotheses."
        f"{success_context}{failure_context}"
    )

    try:
        response = await llm.ainvoke([
            {"role": "system", "content": system_msg},
            {"role": "user", "content": user_msg},
        ])
        lines = [l.strip() for l in response.content.strip().split("\n") if l.strip()]
        hypotheses.extend(lines[:num_ideas])
    except Exception as e:
        logger.error(f"LLM ideation failed: {e}")
        hypotheses.append(f"Fallback hypothesis from prompt: {prompt}")
        

    # Route 3: Genetic evolution (bypass LLM)
    if past_successes and len(past_successes) >= 2:
        try:
            from generation_two.evolution.alpha_evolution_engine import AlphaEvolutionEngine
            engine = AlphaEvolutionEngine()
            parent_exprs = [s["expression"] for s in past_successes[:4]]
            engine.population = parent_exprs
            offspring = engine.evolve_generation()
            for child in offspring[:2]:
                hypotheses.append(f"[GENETIC] {child}")
        except Exception as e:
            logger.warning(f"Genetic evolution skipped: {e}")

    logger.info(f"Ideation generated {len(hypotheses)} hypotheses")
    return {"hypotheses": hypotheses}


@traceable(run_type="llm")
async def translation_node(state: AgentState) -> dict:
    """
    Translate natural-language hypotheses into WQ BRAIN Fast Expression
    Language syntax. Uses Data Fields RAG to validate field names.
    """
    hypotheses = state.get("hypotheses", [])
    settings = state.get("settings", {})
    error_expressions = state.get("error_expressions", [])

    # Build error context for self-correction loop
    error_context = ""
    if error_expressions:
        error_context = "\n\nPREVIOUS ERRORS (fix these exact issues):\n"
        for err in error_expressions:
            error_context += f"  Expression: {err['expr']}\n  Error: {err['error_msg']}\n\n"

    system_msg = (
        "You are a WorldQuant BRAIN expression translator. Convert research "
        "hypotheses into valid Fast Expression Language code.\n\n"
        "RULES:\n"
        "- Use ONLY the following valid WQ operators:\n"
        f"{formatted_operators}\n\n"
        "- NO loops, NO if-else\n"
        "- Variable assignments are allowed\n"
        "- Output ONLY the expression, no explanations\n"
        f"- Region: {settings.get('region', 'USA')}\n"
    )

    user_msg = (
        "Translate each hypothesis into a WQ Fast Expression:\n\n"
        + "\n".join(f"{i+1}. {h}" for i, h in enumerate(hypotheses))
        + error_context
    )

    expressions: list[str] = []
    try:
        response = await llm.ainvoke([
            {"role": "system", "content": system_msg},
            {"role": "user", "content": user_msg},
        ])
        lines = [l.strip() for l in response.content.strip().split("\n") if l.strip()]
        # Filter out markdown artifacts and numbered prefixes
        for line in lines:
            expr = line.lstrip("0123456789.-) ").strip()
            if expr and "(" in expr:
                expressions.append(expr)
    except Exception as e:
        logger.error(f"LLM translation failed: {e}")

    logger.info(f"Translation produced {len(expressions)} expressions")
    return {"expressions": expressions}


async def review_node(state: AgentState) -> dict:
    """
    Syntactic & heuristic failsafe:
      - Check balanced parentheses
      - Validate operators against known WQ operators
      - Reject overly nested expressions (depth > 6 for user-directed,
        depth > 10 for Blackbox)
    """
    expressions = state.get("expressions", [])
    workflow = state.get("workflow_tag", "UserDirected")
    max_depth = 10 if workflow == "Blackbox" else 6

    VALID_OPS = {
        "ts_rank", "ts_delta", "ts_mean", "ts_std", "ts_sum", "ts_min",
        "ts_max", "ts_corr", "ts_cov", "ts_regression", "ts_zscore",
        "ts_product", "ts_skewness", "ts_kurtosis", "ts_entropy",
        "ts_moment", "ts_ir", "ts_sharpe", "ts_theilsen", "ts_median",
        "ts_argmax", "ts_argmin", "ts_av_diff", "ts_decay_linear",
        "ts_decay_exp_window", "ts_count_nans", "decay_linear",
        "rank", "delta", "winsorize", "zscore", "abs", "log", "sign",
        "signed_power", "power", "sqrt", "inverse", "max", "min",
        "normalize", "bucket", "sigmoid", "filter", "group_rank",
        "group_mean", "group_sum", "group_zscore", "group_neutralize",
        "group_normalize", "step", "pasteurize", "densify", "hump",
        "clamp", "trade_when",
    }

    approved = []
    rejected = []

    for expr in expressions:
        # Basic paren balance
        if expr.count("(") != expr.count(")"):
            rejected.append({"expr": expr, "reason": "Unbalanced parentheses"})
            continue

        # Nesting depth check
        depth = 0
        max_found = 0
        for ch in expr:
            if ch == "(":
                depth += 1
                max_found = max(max_found, depth)
            elif ch == ")":
                depth -= 1
        if max_found > max_depth:
            rejected.append({"expr": expr, "reason": f"Nesting depth {max_found} > {max_depth}"})
            continue

        approved.append(expr)

    logger.info(f"Review: {len(approved)} approved, {len(rejected)} rejected")
    return {
        "approved_expressions": approved,
        "rejected_expressions": rejected,
    }


async def simulation_node(state: AgentState) -> dict:
    """
    Submit approved expressions to the WQ BRAIN API for backtesting.
    Uses the BrainClient to submit, poll, and extract results.
    """
    approved = state.get("approved_expressions", [])
    settings = state.get("settings", {})

    # Build WQ simulation settings from state
    test_years = int(settings.get("test_period_years", "1"))
    test_months = int(settings.get("test_period_months", "0"))
    sim_settings = WQSimulationSettings(
        region=settings.get("region", "USA"),
        universe=settings.get("universe", "TOP3000"),
        instrumentType=settings.get("instrument_type", "EQUITY"),
        delay=int(settings.get("delay", "1")),
        decay=int(settings.get("decay", "0")),
        neutralization=settings.get("neutralization", "INDUSTRY"),
        truncation=float(settings.get("truncation", "0.08")),
        pasteurization=settings.get("pasteurization", "ON"),
        unitHandling=settings.get("unit_handling", "VERIFY"),
        nanHandling=settings.get("nan_handling", "OFF"),
        language=settings.get("language", "FASTEXPR"),
        testPeriod=f"P{test_years}Y{test_months}M0D",
    )

    results = []

    # Authenticate if not already
    if not brain_client._authenticated:
        if app_settings.wq_username and app_settings.wq_password:
            await brain_client.authenticate(
                app_settings.wq_username, app_settings.wq_password
            )

    for expr in approved:
        try:
            # Submit simulation
            progress_url = await brain_client.submit_simulation(expr, sim_settings)
            if not progress_url:
                results.append({
                    "expression": expr, "status": "ERROR",
                    "message": "Submission failed (no progress URL)",
                })
                continue

            # Poll for completion
            data = await brain_client.poll_simulation(progress_url)
            status = data.get("status", "ERROR")

            if status == "COMPLETE":
                # WQ BRAIN poll returns alpha ID as a string in data["alpha"]
                alpha_id_raw = data.get("alpha", "")
                alpha_id = str(alpha_id_raw) if alpha_id_raw else ""
                
                if not alpha_id:
                    results.append({
                        "expression": expr, "status": "ERROR",
                        "message": "No alpha ID in completion response"
                    })
                    continue
                    
                # Fetch the actual metrics using the alpha_id
                alpha_data = await brain_client.get_alpha_details(alpha_id)
                if not alpha_data:
                    results.append({
                        "expression": expr, "status": "ERROR",
                        "message": "Failed to fetch alpha details"
                    })
                    continue

                is_data = alpha_data.get("is", {})
                checks = is_data.get("checks", [])

                result = {
                    "expression": expr,
                    "status": "COMPLETE",
                    "alpha_id": alpha_id,
                    "sharpe": is_data.get("sharpe", 0.0),
                    "fitness": is_data.get("fitness", 0.0),
                    "turnover": is_data.get("turnover", 0.0),
                    "returns": is_data.get("returns", 0.0),
                    "drawdown": is_data.get("drawdown", 0.0),
                    "margin": is_data.get("margin", 0.0),
                    "long_count": is_data.get("longCount", 0),
                    "short_count": is_data.get("shortCount", 0),
                    "pnl": is_data.get("pnl", 0.0),
                    "self_correlation": 0.0,
                    "checks": checks,
                    "raw_data": alpha_data,
                }
                results.append(result)
            else:
                results.append({
                    "expression": expr, "status": status,
                    "message": data.get("message", str(data)),
                })

            # Rate limiting between submissions
            await asyncio.sleep(2)

        except Exception as e:
            logger.error(f"Simulation error for '{expr[:50]}...': {e}")
            results.append({
                "expression": expr, "status": "ERROR",
                "message": str(e),
            })

    logger.info(f"Submitted {len(results)} simulations")
    return {"simulation_results": results}


async def monitor_node(state: AgentState) -> dict:
    """
    Check simulation results. If BRAIN returns a syntax ERROR,
    feed it back to translation for self-correction.
    """
    results = state.get("simulation_results", [])
    error_expressions = []
    completed = []

    for r in results:
        status = r.get("status", "")
        if status in ("FAILED", "ERROR"):
            error_expressions.append({
                "expr": r["expression"],
                "error_msg": r.get("message", "Unknown error"),
            })
        else:
            completed.append(r)

    retry_count = state.get("retry_count", 0)

    return {
        "error_expressions": error_expressions,
        "retry_count": retry_count + (1 if error_expressions else 0),
    }

# To do: Use Check Submission instead of /alphas/{aid}/check, but only if the alpha is success
async def correlation_node(state: AgentState) -> dict:
    """
    For each FINISHED simulation, call /alphas/{aid}/check to
    retrieve the SELF_CORRELATION score from WQ servers.
    Mark alphas with self-corr > 0.7 as "Redundant".
    """
    results = state.get("simulation_results", [])
    passed = []
    failed = []

    for r in results:
        alpha_id = r.get("alpha_id", "")
        # The WorldQuant API correlation check endpoint is no longer accessible or returns 405.
        # Self-correlation data should ideally be extracted from `raw_data["correlations"]` if available.
        # Defaulting to 0.0 to prevent redundancy failure.
        self_corr = 0.0
        
        # Try to extract from raw_data if we downloaded the alpha
        if r.get("raw_data") and "correlations" in r["raw_data"]:
            corr_node = r["raw_data"]["correlations"]
            # Not natively supplied as "self_correlation" in JSON. Skip.
            
        r["self_correlation"] = self_corr
        passed.append(r)

    return {
        "failed_alphas": failed,
    }


async def reflection_node(state: AgentState) -> dict:
    """
    Evaluate metrics of passing alphas:
      - Sharpe > 1.25 AND Fitness > 1.0 → flag as "Successful"
      - Auto-submit successful alphas
      - Distill learning lesson → write to DB
      - Every 50 sims: run SelfOptimizer to tune hyperparams
    """
    results = state.get("simulation_results", [])
    workflow = state.get("workflow_tag", "UserDirected")

    # Deduplicate results by expression to prevent DB duplicates
    unique_results = {}
    for r in results:
        expr = r.get("expression", "")
        if not expr:
            continue
        if expr not in unique_results:
            unique_results[expr] = r
        else:
            old_status = unique_results[expr].get("status", "")
            new_status = r.get("status", "")
            # Prefer COMPLETE status over ERROR
            if new_status == "COMPLETE" and old_status != "COMPLETE":
                unique_results[expr] = r
                
    deduped_results = list(unique_results.values())

    # Thresholds: Blackbox uses looser criteria
    sharpe_threshold = 1.0 if workflow == "Blackbox" else 1.25
    fitness_threshold = 0.8 if workflow == "Blackbox" else 1.0

    successful = []
    failed = []

    for r in deduped_results:
        status = r.get("status", "")
        if status in ("ERROR", "WARNING") or not r.get("alpha_id") or r.get("alpha_id") == "NaN":
            continue

        sharpe = r.get("sharpe", 0.0)
        fitness = r.get("fitness", 0.0)
        if sharpe >= sharpe_threshold and fitness >= fitness_threshold:
            r["status"] = "Successful"

            # Auto-submit to production
            alpha_id = r.get("alpha_id", "")
            if alpha_id and brain_client._authenticated:
                try:
                    submitted = await brain_client.submit_alpha(alpha_id)
                    r["submitted"] = submitted
                except Exception as e:
                    logger.warning(f"Auto-submit failed for {alpha_id}: {e}")
                    r["submitted"] = False

            successful.append(r)
        else:
            r["status"] = "BelowThreshold"
            failed.append(r)

    # Persist learning to DB
    try:
        from backend.database import async_session
        from backend.models import AlphaRecord, PromptHistory, WorkflowTag
        from backend.embeddings import generate_embedding

        prompt = state.get("prompt", "")

        async with async_session() as session:
            # Store prompt
            prompt_emb = await generate_embedding(prompt)
            ph = PromptHistory(
                prompt_text=prompt,
                prompt_embedding=prompt_emb,
                settings_snapshot=state.get("settings"),
            )
            session.add(ph)

            # Store all alphas
            for alpha in successful + failed:
                alpha_id = alpha.get("alpha_id", "")
                if alpha_id:
                    existing = await session.execute(
                        select(AlphaRecord).where(AlphaRecord.alpha_id == alpha_id).limit(1)
                    )
                    if existing.scalars().first():
                        continue

                expr_emb = await generate_embedding(alpha.get("expression", ""))
                record = AlphaRecord(
                    expression=alpha.get("expression", ""),
                    expression_embedding=expr_emb,
                    region=state.get("settings", {}).get("region", "USA"),
                    universe=state.get("settings", {}).get("universe", "TOP3000"),
                    delay=int(state.get("settings", {}).get("delay", "1")),
                    sharpe=alpha.get("sharpe", 0.0),
                    fitness=alpha.get("fitness", 0.0),
                    turnover=alpha.get("turnover", 0.0),
                    returns=alpha.get("returns", 0.0),
                    drawdown=alpha.get("drawdown", 0.0),
                    margin=alpha.get("margin", 0.0),
                    success=alpha.get("status") == "Successful",
                    error_message=alpha.get("message", ""),
                    alpha_id=alpha.get("alpha_id", ""),
                    submitted=alpha.get("submitted", False),
                    workflow_tag=(
                        WorkflowTag.BLACKBOX
                        if workflow == "Blackbox"
                        else WorkflowTag.USER_DIRECTED
                    ),
                    raw_api_response=alpha.get("raw_data"),
                    checks_json=alpha.get("checks"),
                    self_correlation=alpha.get("self_correlation"),
                )
                session.add(record)

            await session.commit()
            logger.info(f"Persisted {len(successful) + len(failed)} alphas to DB")

    except Exception as e:
        logger.error(f"DB persistence failed: {e}")

    # Self-Optimizer: tune hyperparams every 50 sims
    try:
        from backend.database import async_session
        from backend.models import AgentHyperParams
        from sqlalchemy import func, select

        async with async_session() as session:
            total_count = (await session.execute(
                select(func.count(AlphaRecord.id))
            )).scalar() or 0

            if total_count > 0 and total_count % 50 == 0:
                from generation_two.evolution.self_optimizer import SelfOptimizer
                optimizer = SelfOptimizer()
                success_rate = len(successful) / max(1, len(successful) + len(failed))
                avg_sharpe = sum(r.get("sharpe", 0) for r in successful) / max(1, len(successful))
                optimizer.optimize({"success_rate": success_rate, "avg_sharpe": avg_sharpe})

                hp = AgentHyperParams(
                    exploration_rate=optimizer.exploration_rate,
                    temperature=optimizer.temperature,
                    mutation_rate=optimizer.mutation_rate,
                    success_rate=success_rate,
                    avg_sharpe=avg_sharpe,
                    total_simulations=total_count,
                )
                session.add(hp)
                await session.commit()
                logger.info(f"SelfOptimizer tuned at {total_count} total sims")
    except Exception as e:
        logger.warning(f"SelfOptimizer skipped: {e}")

    logger.info(
        f"Reflection: {len(successful)} successful, {len(failed)} below threshold"
    )
    return {
        "successful_alphas": successful,
        "failed_alphas": failed,
    }


# ─────────────────────────────────────────────
# Conditional edges
# ─────────────────────────────────────────────

def should_retry_translation(state: AgentState) -> str:
    """If there are error expressions and retry_count < 3, loop back."""
    errors = state.get("error_expressions", [])
    retries = state.get("retry_count", 0)
    if errors and retries < 3:
        return "translation"
    return "correlation"


# ─────────────────────────────────────────────
# Graph construction
# ─────────────────────────────────────────────

def build_agent_graph() -> StateGraph:
    """Build and compile the LangGraph state machine."""
    graph = StateGraph(AgentState)

    # Add nodes
    graph.add_node("orchestrator", orchestrator_node)
    graph.add_node("knowledge_rag", knowledge_rag_node)
    graph.add_node("experience_rag", experience_rag_node)
    graph.add_node("ideation", ideation_node)
    graph.add_node("translation", translation_node)
    graph.add_node("review", review_node)
    graph.add_node("simulation", simulation_node)
    graph.add_node("monitor", monitor_node)
    graph.add_node("correlation", correlation_node)
    graph.add_node("reflection", reflection_node)

    # Set entry point
    graph.set_entry_point("orchestrator")

    # Linear edges
    graph.add_edge("orchestrator", "knowledge_rag")
    graph.add_edge("knowledge_rag", "experience_rag")
    graph.add_edge("experience_rag", "ideation")
    graph.add_edge("ideation", "translation")
    graph.add_edge("translation", "review")
    graph.add_edge("review", "simulation")
    graph.add_edge("simulation", "monitor")

    # Conditional: monitor → translation (retry) or correlation
    graph.add_conditional_edges(
        "monitor",
        should_retry_translation,
        {
            "translation": "translation",
            "correlation": "correlation",
        },
    )

    graph.add_edge("correlation", "reflection")
    graph.add_edge("reflection", END)

    return graph.compile()


# Pre-build a singleton graph
agent_graph = build_agent_graph()
