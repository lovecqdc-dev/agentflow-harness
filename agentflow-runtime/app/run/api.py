import hmac

from fastapi import APIRouter, Header, HTTPException, Request, status

from app.run.models import RunControlDecision, RunStartDecision
from app.run.service import RunControlService, RunStartService
from app.review.models import ReviewDecision
from app.review.service import HumanReviewService
from app.schemas import (
    RuntimeReviewDecisionRequest,
    RuntimeReviewDecisionResponse,
    RuntimeRunControlRequest,
    RuntimeRunRequest,
    RuntimeRunResponse,
)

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


def _run_control_service(request: Request) -> RunControlService:
    """获取共享控制服务；数据库控制边界尚未就绪时拒绝请求。"""
    service = getattr(request.app.state, "run_control_service", None)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Runtime run control service is not ready.",
        )
    return service


def _human_review_service(request: Request) -> HumanReviewService:
    """获取共享审批服务；数据库审批边界尚未就绪时拒绝请求。"""
    service = getattr(request.app.state, "human_review_service", None)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Runtime human review service is not ready.",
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


@router.post("/{run_id}/resume", response_model=RuntimeRunResponse)
async def resume_run(
    run_id: str,
    body: RuntimeRunControlRequest,
    request: Request,
    internal_token: str | None = Header(default=None, alias="X-AgentFlow-Internal-Token"),
) -> RuntimeRunResponse:
    """恢复 PAUSED Run；普通恢复不能替代 WAITING_REVIEW 的审核结论。"""
    _require_internal_token(request, internal_token)
    if body.run_id != run_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Path runId does not match request body.",
        )
    result = await _run_control_service(request).resume(
        body.tenant_id,
        run_id,
        body.requested_by,
        "INTERNAL_HTTP",
    )
    if result.decision in {
        RunControlDecision.RESUMED,
        RunControlDecision.ALREADY_APPLIED,
    }:
        return RuntimeRunResponse(
            runId=run_id,
            status=result.run_status or "RUNNING",
            message=(
                "Runtime resumed the Run."
                if result.decision == RunControlDecision.RESUMED
                else "Runtime already applied this resume request."
            ),
        )
    _raise_control_error(result.decision, "resumed")


@router.post("/{run_id}/cancel", response_model=RuntimeRunResponse)
async def cancel_run(
    run_id: str,
    body: RuntimeRunControlRequest,
    request: Request,
    internal_token: str | None = Header(default=None, alias="X-AgentFlow-Internal-Token"),
) -> RuntimeRunResponse:
    """将允许状态下的 Run 原子取消，并使全部未完成执行租约失效。"""
    _require_internal_token(request, internal_token)
    if body.run_id != run_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Path runId does not match request body.",
        )
    result = await _run_control_service(request).cancel(
        body.tenant_id,
        run_id,
        body.requested_by,
        "INTERNAL_HTTP",
    )
    if result.decision in {
        RunControlDecision.CANCELED,
        RunControlDecision.ALREADY_APPLIED,
    }:
        return RuntimeRunResponse(
            runId=run_id,
            status=result.run_status or "CANCELED",
            message=(
                "Runtime canceled the Run."
                if result.decision == RunControlDecision.CANCELED
                else "Runtime already applied this cancel request."
            ),
        )
    _raise_control_error(result.decision, "canceled")


@router.post(
    "/{run_id}/reviews/{review_id}/approve",
    response_model=RuntimeReviewDecisionResponse,
)
async def approve_review(
    run_id: str,
    review_id: int,
    body: RuntimeReviewDecisionRequest,
    request: Request,
    internal_token: str | None = Header(default=None, alias="X-AgentFlow-Internal-Token"),
) -> RuntimeReviewDecisionResponse:
    """批准同租户待审核 Tool Call，但不在当前 HTTP 请求中执行适配器。"""
    return await _decide_review(
        run_id,
        review_id,
        body,
        request,
        internal_token,
        approved=True,
    )


@router.post(
    "/{run_id}/reviews/{review_id}/reject",
    response_model=RuntimeReviewDecisionResponse,
)
async def reject_review(
    run_id: str,
    review_id: int,
    body: RuntimeReviewDecisionRequest,
    request: Request,
    internal_token: str | None = Header(default=None, alias="X-AgentFlow-Internal-Token"),
) -> RuntimeReviewDecisionResponse:
    """驳回同租户待审核 Tool Call，并在不产生副作用的情况下终止 Run。"""
    return await _decide_review(
        run_id,
        review_id,
        body,
        request,
        internal_token,
        approved=False,
    )


async def _decide_review(
    run_id: str,
    review_id: int,
    body: RuntimeReviewDecisionRequest,
    request: Request,
    internal_token: str | None,
    approved: bool,
) -> RuntimeReviewDecisionResponse:
    """交叉校验路径与请求体后，将审批结果映射为稳定内部 HTTP 契约。"""
    _require_internal_token(request, internal_token)
    if body.run_id != run_id or body.review_id != review_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Path identity does not match request body.",
        )
    service = _human_review_service(request)
    if approved:
        result = await service.approve(
            body.tenant_id,
            run_id,
            review_id,
            body.requested_by,
            body.comment,
            "INTERNAL_HTTP",
        )
    else:
        result = await service.reject(
            body.tenant_id,
            run_id,
            review_id,
            body.requested_by,
            body.comment,
            "INTERNAL_HTTP",
        )
    if result.decision in {
        ReviewDecision.APPROVED,
        ReviewDecision.REJECTED,
        ReviewDecision.ALREADY_APPLIED,
    }:
        return RuntimeReviewDecisionResponse(
            runId=run_id,
            reviewId=review_id,
            reviewStatus=result.review_status or ("APPROVED" if approved else "REJECTED"),
            runStatus=result.run_status or ("RUNNING" if approved else "FAILED"),
            message=(
                "Runtime committed the Human Review decision."
                if result.decision != ReviewDecision.ALREADY_APPLIED
                else "Runtime already applied this Human Review decision."
            ),
        )
    if result.decision == ReviewDecision.NOT_FOUND:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Human Review not found.",
        )
    if result.decision == ReviewDecision.REVIEWER_FORBIDDEN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Reviewer is not authorized.",
        )
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="Human Review cannot be decided from its current state.",
    )


def _raise_control_error(decision: RunControlDecision, operation: str) -> None:
    """将稳定控制决策映射为不泄露数据库细节的内部 HTTP 状态。"""
    if decision == RunControlDecision.NOT_FOUND:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Run not found.",
        )
    if decision == RunControlDecision.REQUESTER_INACTIVE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Run control requester is not active.",
        )
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=f"Run cannot be {operation} from its current state.",
    )
