"""
WorldQuant BRAIN HTTP Client.

Wraps the authentication, simulation submission, polling, result retrieval,
and alpha-check logic extracted from generation_two's SimulatorTester and
CredentialManager into a clean async interface for our FastAPI backend.
"""

import logging
import time
import json
import asyncio
from dataclasses import dataclass, asdict
from typing import Optional, Dict, Any, List

import httpx

from backend.config import settings as app_settings

logger = logging.getLogger(__name__)

BASE_URL = "https://api.worldquantbrain.com"


# ── Dataclasses (kept compatible with generation_two) ──

@dataclass
class WQSimulationSettings:
    """Settings payload sent to the /simulations endpoint."""
    region: str = "USA"
    universe: str = "TOP3000"
    instrumentType: str = "EQUITY"
    delay: int = 1
    decay: int = 0
    neutralization: str = "INDUSTRY"
    truncation: float = 0.08
    pasteurization: str = "ON"
    unitHandling: str = "VERIFY"
    nanHandling: str = "OFF"
    language: str = "FASTEXPR"
    visualization: bool = False
    testPeriod: str = "P5Y0M0D"


@dataclass
class WQSimulationResult:
    """Parsed result from a completed WorldQuant simulation."""
    expression: str
    region: str
    alpha_id: str = ""
    sharpe: float = 0.0
    fitness: float = 0.0
    turnover: float = 0.0
    returns: float = 0.0
    drawdown: float = 0.0
    margin: float = 0.0
    long_count: int = 0
    short_count: int = 0
    pnl: float = 0.0
    volatility: float = 0.0
    max_drawdown: float = 0.0
    self_correlation: float = 0.0
    correlations: dict = None
    checks: list = None
    success: bool = False
    error_message: str = ""
    raw_data: dict = None


class BrainClient:
    """
    Async HTTP client for the WorldQuant BRAIN API.

    Lifecycle:
        client = BrainClient()
        await client.authenticate("user@example.com", "password")
        result = await client.simulate("rank(-delta(close, 3))", settings)
        await client.close()
    """

    def __init__(self):
        self._client = httpx.AsyncClient(timeout=60.0)
        self._authenticated = False

    # ── Auth ──

    async def authenticate(self, username: str, password: str) -> bool:
        """Authenticate with WorldQuant BRAIN (mirrors CredentialManager)."""
        try:
            resp = await self._client.post(
                f"{BASE_URL}/authentication",
                auth=(username, password),
            )
            if resp.status_code == 201:
                logger.info("✅ Authenticated with WorldQuant BRAIN")
                self._authenticated = True
                return True
            else:
                logger.error(f"❌ Auth failed: {resp.status_code} – {resp.text[:200]}")
                return False
        except Exception as e:
            logger.error(f"❌ Auth error: {e}")
            return False

    # ── Simulation ──

    async def submit_simulation(
        self, expression: str, sim_settings: WQSimulationSettings
    ) -> Optional[str]:
        """
        POST /simulations – submit an alpha for backtesting.

        Returns the progress URL (Location header) or None.
        """
        payload = {
            "type": "REGULAR",
            "settings": asdict(sim_settings),
            "regular": expression,
        }
        try:
            resp = await self._client.post(f"{BASE_URL}/simulations", json=payload)
            if resp.status_code == 201:
                progress_url = resp.headers.get("Location", "")
                logger.info(f"Simulation submitted → {progress_url}")
                return progress_url
            elif resp.status_code == 401:
                logger.warning("Session expired – need re-auth")
                return None
            else:
                logger.error(f"Submit failed: {resp.status_code} – {resp.text[:300]}")
                return None
        except Exception as e:
            logger.error(f"Submit error: {e}")
            return None

    # ── Polling ──

    async def poll_simulation(
        self, progress_url: str, max_wait: int = 300, interval: int = 5
    ) -> Dict[str, Any]:
        """
        Poll the progress URL until COMPLETE, ERROR, or timeout.

        Returns the final JSON payload from the API.
        """
        start = time.time()
        while time.time() - start < max_wait:
            try:
                resp = await self._client.get(progress_url)
                if resp.status_code == 401:
                    return {"status": "ERROR", "message": "Authentication expired"}
                if resp.status_code != 200:
                    await asyncio.sleep(interval)
                    continue
                data = resp.json()
                status = data.get("status", "UNKNOWN")
                if status == "COMPLETE":
                    return data
                if status in ("FAILED", "ERROR"):
                    return data
                await asyncio.sleep(interval)
            except Exception as e:
                logger.error(f"Poll error: {e}")
                await asyncio.sleep(interval)
        return {"status": "ERROR", "message": "Simulation timeout"}

    # ── Result retrieval ──

    async def get_alpha_details(self, alpha_id: str) -> Optional[Dict]:
        """GET /alphas/{alpha_id} – fetch full metrics and correlation data."""
        try:
            resp = await self._client.get(f"{BASE_URL}/alphas/{alpha_id}")
            if resp.status_code == 200:
                return resp.json()
            logger.error(f"Alpha details failed: {resp.status_code}")
            return None
        except Exception as e:
            logger.error(f"Alpha details error: {e}")
            return None

    # ── Alpha submission ── # Alphas will be submit manually, no need for this code

    # async def submit_alpha(self, alpha_id: str) -> bool:
    #     """POST /alphas/{alpha_id}/submit – push to production."""
    #     try:
    #         resp = await self._client.post(f"{BASE_URL}/alphas/{alpha_id}/submit")
    #         if resp.status_code in (200, 201):
    #             logger.info(f"✅ Alpha {alpha_id} submitted to production")
    #             return True
    #         logger.error(f"Alpha submit failed: {resp.status_code}")
    #         return False
    #     except Exception as e:
    #         logger.error(f"Alpha submit error: {e}")
    #         return False

    # ── Data fields ──

    async def fetch_data_fields(
        self, region: str, delay: int = 1, universe: str = "TOP3000"
    ) -> List[Dict]:
        """
        GET /data-fields – fetch available data fields for a region.
        Mirrors DataFieldFetcher from generation_two.
        """
        all_fields = []
        categories = ["fundamental", "analyst", "model", "news", "alternative"]
        dataset_ids: list[str] = []

        for cat in categories:
            try:
                resp = await self._client.get(
                    f"{BASE_URL}/data-sets",
                    params={
                        "category": cat,
                        "delay": delay,
                        "instrumentType": "EQUITY",
                        "region": region,
                        "universe": universe,
                        "limit": 20,
                    },
                )
                if resp.status_code == 200:
                    for ds in resp.json().get("results", []):
                        if ds.get("id"):
                            dataset_ids.append(ds["id"])
            except Exception as e:
                logger.warning(f"Dataset fetch ({cat}): {e}")

        dataset_ids = list(set(dataset_ids))[:10]

        for ds_id in dataset_ids:
            page = 1
            while page <= 5:
                try:
                    resp = await self._client.get(
                        f"{BASE_URL}/data-fields",
                        params={
                            "dataset.id": ds_id,
                            "delay": delay,
                            "instrumentType": "EQUITY",
                            "region": region,
                            "universe": universe,
                            "limit": 50,
                            "page": page,
                        },
                    )
                    if resp.status_code == 200:
                        fields = resp.json().get("results", [])
                        if not fields:
                            break
                        all_fields.extend(fields)
                        page += 1
                    else:
                        break
                except Exception:
                    break

        # Dedup
        seen: dict[str, dict] = {}
        for f in all_fields:
            fid = f.get("id", "")
            if fid and fid not in seen:
                seen[fid] = f
        return list(seen.values())

    # ── Fetch user alphas ──

    async def fetch_user_alphas(self, limit: int = 100) -> List[Dict]:
        """
        GET /users/self/alphas – fetch all simulated/submitted alphas
        for the currently authenticated user.
        Paginates through results up to `limit` total.
        """
        all_alphas = []
        offset = 0
        page_size = 50

        while len(all_alphas) < limit:
            try:
                resp = await self._client.get(
                    f"{BASE_URL}/users/self/alphas",
                    params={
                        "limit": min(page_size, limit - len(all_alphas)),
                        "offset": offset,
                        "order": "-dateCreated",
                    },
                )
                if resp.status_code == 200:
                    data = resp.json()
                    results = data.get("results", [])
                    if not results:
                        break
                    all_alphas.extend(results)
                    offset += len(results)
                    # If fewer results than page_size, we've reached the end
                    if len(results) < page_size:
                        break
                elif resp.status_code == 401:
                    logger.warning("Session expired during alpha fetch")
                    break
                else:
                    logger.error(f"Fetch user alphas failed: {resp.status_code} – {resp.text[:300]}")
                    break
            except Exception as e:
                logger.error(f"Fetch user alphas error: {e}")
                break

        logger.info(f"Fetched {len(all_alphas)} alphas for user")
        return all_alphas

    # ── Cleanup ──

    async def close(self):
        await self._client.aclose()
