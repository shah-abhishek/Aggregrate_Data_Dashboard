import asyncio
from app.db import create_db_pool
from app.chat_widgets import build_chat_widgets, detect_chart_request
import json

async def main():
    pool = await create_db_pool()
    question = "Show me the sales trend for Dubai Marina over the last 18 months"
    print("Detected Request:", json.dumps(detect_chart_request(question), indent=2))
    
    async with pool.acquire() as conn:
        widgets = await build_chat_widgets(conn, question=question)
        print("Widgets:", json.dumps(widgets, indent=2))
    
    await pool.close()

if __name__ == "__main__":
    asyncio.run(main())
