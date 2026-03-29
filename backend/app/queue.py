from arq import create_pool
from arq.connections import RedisSettings

from app.settings import settings


def redis_settings() -> RedisSettings:
    return RedisSettings.from_dsn(settings.redis_url)


async def create_redis_pool():
    return await create_pool(redis_settings())
