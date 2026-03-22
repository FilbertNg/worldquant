import asyncio
import json
from backend.database import async_session
from backend.models import AlphaRecord
from sqlalchemy import select
from backend.brain_client import BrainClient
from backend.config import settings

async def main():
    # 1. Get an alpha_id
    alpha_id = None
    async with async_session() as session:
        result = await session.execute(
            select(AlphaRecord).where(AlphaRecord.alpha_id != '').limit(1)
        )
        record = result.scalars().first()
        if record:
            alpha_id = record.alpha_id
    
    if not alpha_id:
        print("No alpha_id found in DB.")
        return
        
    print(f"Testing alpha_id: {alpha_id}")
    
    # 2. Fetch using BrainClient
    client = BrainClient()
    await client.authenticate(settings.wq_username, settings.wq_password)
    details = await client.get_alpha_details(alpha_id)
    
    print("--- ALPHA DETAILS ---")
    print(json.dumps(details, indent=2))
    
    await client.close()

if __name__ == "__main__":
    asyncio.run(main())
