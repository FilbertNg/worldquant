"""
Blackbox Data Mining Loop.

A continuously running background task that generates and simulates alphas
at high throughput. Results are tagged with WorkflowTag.BLACKBOX in the
database. Rate-limited to avoid WQ BRAIN API spam/block.
"""

import logging
import asyncio
from datetime import datetime

from backend.config import settings as app_settings
from backend.orchestrator import agent_graph, AgentState

logger = logging.getLogger(__name__)


class BlackboxRunner:
    """
    Manages the autonomous Blackbox mining loop.

    Usage:
        runner = BlackboxRunner()
        asyncio.create_task(runner.start())   # fire-and-forget
        runner.stop()                         # graceful shutdown
    """

    def __init__(self):
        self.running = False
        self.total_simulated = 0
        self.total_passed = 0
        self.batch_size = app_settings.blackbox_batch_size
        self.interval = app_settings.blackbox_interval_seconds
        self._task: asyncio.Task | None = None

    # ── Control ──

    async def start(self):
        """Begin the continuous loop."""
        if self.running:
            logger.warning("Blackbox is already running")
            return
        self.running = True
        logger.info(
            f"🔲 Blackbox started  batch={self.batch_size}  "
            f"interval={self.interval}s"
        )
        self._task = asyncio.create_task(self._loop())

    def stop(self):
        """Signal the loop to stop gracefully."""
        self.running = False
        if self._task:
            self._task.cancel()
        logger.info("🔲 Blackbox stop requested")

    # ── Internal loop ──

    async def _loop(self):
        """Execute batches on a periodic schedule."""
        while self.running:
            try:
                await self._run_batch()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Blackbox batch error: {e}")

            # Rate-limit pause
            await asyncio.sleep(self.interval)

        logger.info("🔲 Blackbox loop exited")

    async def _run_batch(self):
        """
        Generate a batch of alphas via the full LangGraph pipeline
        using the "Blackbox" workflow tag and loosened parameters.
        """
        logger.info(
            f"🔲 Blackbox batch #{self.total_simulated // self.batch_size + 1}  "
            f"({self.batch_size} ideas)"
        )

        # The Blackbox uses a generic exploration prompt
        initial_state: AgentState = {
            "prompt": (
                "Generate diverse alpha expressions exploring different "
                "financial signals. Mix price-volume, fundamental, and "
                "alternative data sources. Prioritise novelty."
            ),
            "settings": {
                "language": "FASTEXPR",
                "instrument_type": "EQUITY",
                "region": app_settings.default_region,
                "universe": app_settings.default_universe,
                "delay": str(app_settings.default_delay),
                "neutralization": "SUBINDUSTRY",
                "decay": "4",
                "truncation": "0.08",
                "pasteurization": "ON",
                "unit_handling": "VERIFY",
                "nan_handling": "OFF",
                "test_period_years": "1",
                "test_period_months": "0",
            },
            "workflow_tag": "Blackbox",
            "num_ideas": self.batch_size,
        }

        # Run the full agent graph
        final_state = await agent_graph.ainvoke(initial_state)

        # Tally results
        successful = final_state.get("successful_alphas", [])
        sim_results = final_state.get("simulation_results", [])
        self.total_simulated += len(sim_results) + len(successful)
        self.total_passed += len(successful)

        logger.info(
            f"🔲 Blackbox batch done  simulated={len(sim_results)}  "
            f"passed={len(successful)}  "
            f"lifetime_total={self.total_simulated}  "
            f"lifetime_passed={self.total_passed}"
        )

    # ── Status ──

    def status(self) -> dict:
        return {
            "running": self.running,
            "total_simulated": self.total_simulated,
            "total_passed": self.total_passed,
            "current_batch_size": self.batch_size,
            "interval_seconds": self.interval,
        }


# Singleton
blackbox_runner = BlackboxRunner()
