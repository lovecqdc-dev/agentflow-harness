import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import asyncpg
import httpx
from fastapi import FastAPI, Request
from redis.asyncio import Redis

from app.config import Settings, settings
from app.executor.repository import PostgresExecutorRepository
from app.executor.service import ExecutorService
from app.planner.client import OpenAICompatiblePlannerClient
from app.planner.repository import PostgresPlannerRepository
from app.planner.service import PlannerService
from app.review.repository import PostgresHumanReviewRepository
from app.review.service import HumanReviewService
from app.run.api import router as run_router
from app.run.consumer import RedisRunConsumer
from app.run.repository import (
    PostgresRunControlRepository,
    PostgresRunStartRepository,
)
from app.run.service import RunControlService, RunStartService
from app.synthesis.client import OpenAICompatibleSynthesisClient
from app.synthesis.policy import SynthesisOutputPolicy
from app.synthesis.repository import PostgresSynthesisRepository
from app.synthesis.service import SynthesisService
from app.tools.adapters.policy_lookup import (
    POLICY_LOOKUP_TOOL_CODE,
    PolicyLookupAdapter,
)
from app.tools.gateway import GovernedToolGateway
from app.tools.policy import ToolGatewayPolicy
from app.tools.registry import ToolAdapterRegistry
from app.tools.repository import PostgresToolGatewayRepository


def create_app(app_settings: Settings | None = None) -> FastAPI:
    """
    创建 Runtime 应用。

    工厂函数使测试可以关闭真实基础设施，同时生产环境仍通过同一个生命周期创建连接池和消费者。
    """
    runtime_settings = app_settings or settings

    @asynccontextmanager
    async def lifespan(runtime_app: FastAPI):
        """按应用生命周期创建并关闭数据库、Redis、HTTP 客户端和后台 Run 消费任务。"""
        runtime_app.state.consumer_status = "DISABLED"
        if not runtime_settings.runtime_consumer_enabled:
            yield
            return

        runtime_settings.validate_runtime()
        pool = None
        redis = None
        http_client = None
        consumer = None
        consumer_task = None

        try:
            pool = await asyncpg.create_pool(
                host=runtime_settings.db_host,
                port=runtime_settings.db_port,
                database=runtime_settings.db_name,
                user=runtime_settings.db_user,
                password=runtime_settings.db_password.get_secret_value(),
                min_size=runtime_settings.db_pool_min_size,
                max_size=runtime_settings.db_pool_max_size,
            )
            redis = Redis(
                host=runtime_settings.redis_host,
                port=runtime_settings.redis_port,
                password=runtime_settings.redis_password.get_secret_value(),
                decode_responses=True,
                health_check_interval=30,
                socket_connect_timeout=5,
            )
            await redis.ping()

            start_service = RunStartService(PostgresRunStartRepository(pool))
            control_service = RunControlService(
                PostgresRunControlRepository(pool)
            )
            human_review_service = HumanReviewService(
                PostgresHumanReviewRepository(pool)
            )
            http_client = httpx.AsyncClient(
                timeout=httpx.Timeout(runtime_settings.planner_request_timeout_seconds)
            )
            planner_service = PlannerService(
                PostgresPlannerRepository(pool),
                OpenAICompatiblePlannerClient(http_client, runtime_settings),
                runtime_settings,
            )
            tool_policy = ToolGatewayPolicy(
                runtime_settings.tool_gateway_max_timeout_seconds
            )
            tool_registry = create_tool_adapter_registry(
                http_client,
                runtime_settings,
            )
            tool_gateway = GovernedToolGateway(
                PostgresToolGatewayRepository(pool, tool_policy),
                tool_policy,
                tool_registry,
            )
            synthesis_service = SynthesisService(
                PostgresSynthesisRepository(
                    pool,
                    max_attempts=runtime_settings.synthesis_retry_count + 1,
                    lease_seconds=(
                        int(runtime_settings.synthesis_request_timeout_seconds) + 10
                    ),
                ),
                OpenAICompatibleSynthesisClient(http_client, runtime_settings),
                SynthesisOutputPolicy(),
                runtime_settings,
            )
            executor_service = ExecutorService(
                PostgresExecutorRepository(pool),
                tool_gateway,
                synthesis_service,
            )
            consumer = RedisRunConsumer(
                redis,
                start_service,
                planner_service,
                executor_service,
                runtime_settings,
            )
            runtime_app.state.run_start_service = start_service
            runtime_app.state.run_control_service = control_service
            runtime_app.state.human_review_service = human_review_service
            runtime_app.state.planner_service = planner_service
            runtime_app.state.tool_gateway = tool_gateway
            runtime_app.state.tool_adapter_registry = tool_registry
            runtime_app.state.synthesis_service = synthesis_service
            runtime_app.state.executor_service = executor_service
            runtime_app.state.run_consumer = consumer
            runtime_app.state.consumer_status = "RUNNING"
            consumer_task = asyncio.create_task(consumer.run(), name="run-dispatch-consumer")
            yield
        finally:
            runtime_app.state.consumer_status = "STOPPING"
            if consumer is not None:
                await consumer.stop()
            if consumer_task is not None:
                consumer_task.cancel()
                await asyncio.gather(consumer_task, return_exceptions=True)
            if redis is not None:
                await redis.aclose()
            if http_client is not None:
                await http_client.aclose()
            if pool is not None:
                await pool.close()
            runtime_app.state.consumer_status = "STOPPED"

    runtime_app = FastAPI(title="AgentFlow Runtime", version="0.1.0", lifespan=lifespan)
    runtime_app.state.settings = runtime_settings
    runtime_app.state.run_start_service = None
    runtime_app.state.run_control_service = None
    runtime_app.state.human_review_service = None
    runtime_app.state.planner_service = None
    runtime_app.state.tool_gateway = None
    runtime_app.state.tool_adapter_registry = None
    runtime_app.state.synthesis_service = None
    runtime_app.state.executor_service = None
    runtime_app.state.consumer_status = (
        "INITIALIZING" if runtime_settings.runtime_consumer_enabled else "DISABLED"
    )
    runtime_app.include_router(run_router)

    @runtime_app.get("/health")
    async def health(request: Request) -> dict:
        """返回进程和消费者状态，不暴露数据库、Redis 或密钥配置。"""
        return {
            "service": "agentflow-runtime",
            "status": "UP",
            "consumerStatus": request.app.state.consumer_status,
            "time": datetime.now(timezone.utc).isoformat(),
        }

    return runtime_app


def create_tool_adapter_registry(
    http_client: httpx.AsyncClient,
    runtime_settings: Settings,
) -> ToolAdapterRegistry:
    """
    创建生产 Tool Adapter 注册表。

    每个适配器必须由独立开关和精确 tool_code 显式注册。未启用的工具保持未注册状态并由
    Tool Gateway 失败关闭，不能回退到通用 HTTP 适配器。
    """
    registry = ToolAdapterRegistry()
    if runtime_settings.policy_lookup_enabled:
        if (
            runtime_settings.policy_lookup_base_url is None
            or runtime_settings.policy_lookup_api_token is None
        ):
            raise ValueError("policy_lookup 配置未通过启动校验。")
        registry.register(
            POLICY_LOOKUP_TOOL_CODE,
            PolicyLookupAdapter(
                http_client=http_client,
                base_url=runtime_settings.policy_lookup_base_url,
                api_token=runtime_settings.policy_lookup_api_token,
                max_response_bytes=(
                    runtime_settings.policy_lookup_max_response_bytes
                ),
                connect_timeout_seconds=(
                    runtime_settings.policy_lookup_connect_timeout_seconds
                ),
                allow_insecure_http=(
                    runtime_settings.policy_lookup_allow_insecure_http
                ),
            ),
        )
    return registry


app = create_app()
