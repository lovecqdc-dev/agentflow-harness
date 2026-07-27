import hmac

from fastapi import APIRouter, Header, HTTPException, Request, status

from app.run.models import RunStartDecision
from app.run.service import RunStartService
from app.schemas import RuntimeRunRequest, RuntimeRunResponse

router = APIRouter(prefix="/runs", tags=["runtime-runs"])


def _require_internal_token(request: Request, provided_token: str | None) -> None:
    """
    校验服务间共享令牌。

    使用常量时间比较减少令牌前缀通过响应耗时被逐步猜测的风险，日志中也不会输出令牌内容。
    """
    expected_token = request.app.state.settings.runtime_internal_token.get_secret_value()
    if len(expected_token) < 32:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Runtime internal authentication is not configured.",
        )
    if provided_token is None or not hmac.compare_digest(provided_token, expected_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid internal service credential.",
        )


def _run_start_service(request: Request) -> RunStartService:
    """从应用生命周期中获取共享启动服务；基础设施未就绪时明确返回 503。"""
    service = getattr(request.app.state, "run_start_service", None)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Runtime run service is not ready.",
        )
    return service


@router.post("/{run_id}/start", response_model=RuntimeRunResponse)
async def start_run(
    run_id: str,
    body: RuntimeRunRequest,
    request: Request,
    internal_token: str | None = Header(default=None, alias="X-AgentFlow-Internal-Token"),
) -> RuntimeRunResponse:
    """
    通过内部 HTTP 契约幂等领取 Run。

    路径和请求体同时携带 runId，二者不一致时直接拒绝，避免代理或调用方拼接错误启动其他任务。
    """
    _require_internal_token(request, internal_token)
    if body.run_id != run_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Path runId does not match request body.",
        )

    result = await _run_start_service(request).start(body.tenant_id, run_id, "INTERNAL_HTTP")
    if result.decision == RunStartDecision.STARTED:
        return RuntimeRunResponse(
            runId=run_id,
            status="ACCEPTED",
            message="Runtime accepted the Run and moved it to PLANNING.",
        )
    if result.decision == RunStartDecision.ALREADY_ACCEPTED:
        return RuntimeRunResponse(
            runId=run_id,
            status="ACCEPTED",
            message="Runtime already accepted this Run.",
        )
    if result.decision == RunStartDecision.NOT_FOUND:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found.")
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="Run cannot be started from its current state.",
    )


@router.post("/{run_id}/resume", status_code=status.HTTP_501_NOT_IMPLEMENTED)
async def resume_run(
    run_id: str,
    request: Request,
    internal_token: str | None = Header(default=None, alias="X-AgentFlow-Internal-Token"),
) -> None:
    """保留受保护的路由，但在恢复语义实现前绝不返回虚假的接受结果。"""
    _require_internal_token(request, internal_token)
    raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail="Run resume is not implemented.")


@router.post("/{run_id}/cancel", status_code=status.HTTP_501_NOT_IMPLEMENTED)
async def cancel_run(
    run_id: str,
    request: Request,
    internal_token: str | None = Header(default=None, alias="X-AgentFlow-Internal-Token"),
) -> None:
    """保留受保护的路由，但在取消状态机实现前绝不返回虚假的接受结果。"""
    _require_internal_token(request, internal_token)
    raise HTTPException(status_code=status.HTTP_501_NOT_IMPLEMENTED, detail="Run cancel is not implemented.")
