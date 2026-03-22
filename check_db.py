import asyncio
import json
from sqlalchemy import select
from backend.database import async_session
from backend.models import AlphaRecord

async def main():
    async with async_session() as session:
        result = await session.execute(select(AlphaRecord).limit(5))
        records = result.scalars().all()
        for r in records:
            print(json.dumps({
                "expr": r.expression,
                "error": r.error_message,
                "raw_api_response": r.raw_api_response,
                "success": r.success,
                "status_code": r.raw_api_response.get("status") if r.raw_api_response else None
            }, indent=2))

if __name__ == "__main__":
    asyncio.run(main())
