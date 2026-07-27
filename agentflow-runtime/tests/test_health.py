from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_health():
    """健康检查在未连接外部基础设施的测试模式下仍应可用。"""
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "UP"
    assert response.json()["consumerStatus"] == "DISABLED"
