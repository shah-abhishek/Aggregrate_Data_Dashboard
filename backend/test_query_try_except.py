import asyncio
from app.db import create_db_pool
from app.chat_widgets import build_chat_widgets

async def main():
    pool = await create_db_pool()
    question = "Show me the sales trend for Dubai Marina over the last 18 months"
    
    try:
        async with pool.acquire() as conn:
            widgets = await build_chat_widgets(
                conn,
                question=question,
                source_object_key=None,
            )
            print(f"Widgets array size: {len(widgets)}")
    except Exception as e:
        print(f"Caught exception: {e}")
    finally:
        await pool.close()

if __name__ == "__main__":
    asyncio.run(main())
