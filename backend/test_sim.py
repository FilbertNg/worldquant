import asyncio
import logging
import json
from backend.brain_client import BrainClient, WQSimulationSettings
from backend.config import settings

logging.basicConfig(level=logging.INFO)

async def main():
    client = BrainClient()
    if not settings.wq_username or not settings.wq_password:
        print("Missing WQ credentials in .env")
        return
        
    print("Authenticating...")
    success = await client.authenticate(settings.wq_username, settings.wq_password)
    if not success:
        print("Authentication failed.")
        return
        
    print("Authenticated successfully.")
    
    # Try a very simple known alpha that should work
    expression = "rank(ts_delta(close, 3))"
    
    sim_settings = WQSimulationSettings(
        region="USA",
        universe="TOP3000",
        instrumentType="EQUITY",
        delay=1,
        decay=0,
        neutralization="INDUSTRY",
        truncation=0.08,
        pasteurization="ON",
        unitHandling="VERIFY",
        nanHandling="OFF",
        language="FASTEXPR",
        testPeriod="P1Y0M0D"
    )
    
    print(f"Submitting expression: {expression}")
    progress_url = await client.submit_simulation(expression, sim_settings)
    
    if not progress_url:
        print("Failed to get progress URL")
        return
        
    print(f"Polling progress URL: {progress_url}")
    data = await client.poll_simulation(progress_url)
    
    print("\n--- RAW API RESPONSE ---")
    print(json.dumps(data, indent=2))
    print("------------------------\n")
    
    alpha = data.get("alpha", {})
    # WQ BRAIN sometimes puts metrics in 'is' (in-sample) or 'alpha' itself, or maybe somewhere else
    is_data = alpha.get("is", {})
    print(f"Extracted 'is' data: {is_data}")
    print(f"Sharpe: {is_data.get('sharpe', 0.0)}")
    
    await client.close()

if __name__ == "__main__":
    asyncio.run(main())
