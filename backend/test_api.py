import asyncio
from backend.database import async_session
from sqlalchemy import select
from backend.models import AlphaRecord
from backend.schemas import AlphaResultResponse

async def main():
    try:
        async with async_session() as session:
            q = select(AlphaRecord).order_by(AlphaRecord.created_at.desc()).limit(100)
            result = await session.execute(q)
            records = result.scalars().all()
            print(f"Found {len(records)} records in DB.")
            
            for r in records:
                try:
                    resp = AlphaResultResponse(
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
                        workflow_tag=r.workflow_tag.value if hasattr(r.workflow_tag, 'value') else str(r.workflow_tag),
                        submitted=r.submitted or False,
                    )
                    print(f"Record {r.id} successfully mapped to response.")
                except Exception as e:
                    print(f"Failed to map record {r.id}: {e}")
                    # Print types of nullable floats to see if None
                    print(f"Sharpe: {r.sharpe} (type: {type(r.sharpe)}), success: {r.success} (type: {type(r.success)})")
                    
    except Exception as e:
        print(f"Database query failed: {e}")

if __name__ == "__main__":
    asyncio.run(main())
