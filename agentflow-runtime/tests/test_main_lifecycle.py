from fastapi.testclient import TestClient

from app import main as runtime_main
from app.config import Settings


class FakePool:
    """记录应用关闭时是否释放了 PostgreSQL 连接池。"""

    def __init__(self):
        self.closed = False

    async def close(self):
        self.closed = True


class FakeRedis:
    """提供应用启动和空队列消费循环需要的最小 Redis 协议。"""

    def __init__(self):
        self.pinged = False
        self.closed = False

    async def ping(self):
        self.pinged = True
        return True

    async def scan_iter(self, match: str, count: int):
        if False:
            yield match

    async def aclose(self):
        self.closed = True


def test_enabled_runtime_starts_and_stops_infrastructure(monkeypatch):
    """启用消费者时，应用生命周期应创建连接、启动消费者并在退出时完整释放资源。"""
    pool = FakePool()
    redis = FakeRedis()

    async def create_pool(**kwargs):
        return pool

    monkeypatch.setattr(runtime_main.asyncpg, "create_pool", create_pool)
    monkeypatch.setattr(runtime_main, "Redis", lambda **kwargs: redis)
    settings = Settings(
        runtime_consumer_enabled=True,
        runtime_internal_token="runtime-lifecycle-test-token-at-least-32-chars",
        runtime_consumer_scan_interval_seconds=0.1,
        llm_base_url="https://llm.example.test/v1",
        llm_api_key="test-api-key",
    )
    app = runtime_main.create_app(settings)

    with TestClient(app) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["consumerStatus"] == "RUNNING"
        assert redis.pinged is True

    assert pool.closed is True
    assert redis.closed is True
    assert app.state.consumer_status == "STOPPED"
