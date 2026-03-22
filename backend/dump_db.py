import asyncio
import json
from backend.database import async_session
from backend.models import AlphaRecord
from sqlalchemy import select

async def main():
    async with async_session() as session:
        result = await session.execute(
            select(AlphaRecord).where(AlphaRecord.raw_api_response != None).limit(5)
        )
        records = result.scalars().all()
        if not records:
            print("No records found in database.")
            return
            
        for r in records:
            print(f"Expression: {r.expression}")
            print(f"Sharpe: {r.sharpe}, Fitness: {r.fitness}")
            
            # Print raw response to see if values exist inside but at different keys
            print("Raw JSON:")
            print(json.dumps(r.raw_api_response, indent=2) if r.raw_api_response else "None")
            print("---")

if __name__ == "__main__":
    asyncio.run(main())
