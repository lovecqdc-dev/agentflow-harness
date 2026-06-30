from datetime import datetime, timezone
from fastapi import FastAPI
from app.schemas import RuntimeRunResponse

app = FastAPI(title="AgentFlow Runtime", version="0.1.0")


@app.get("/health")
async def health() -> dict:
    return {
        "service": "agentflow-runtime",
        "status": "UP",
        "time": datetime.now(timezone.utc).isoformat(),
    }


@app.post("/runtime/runs/{run_id}/start", response_model=RuntimeRunResponse)
async def start_run(run_id: str) -> RuntimeRunResponse:
    return RuntimeRunResponse(
        run_id=run_id,
        status="ACCEPTED",
        message="Runtime start endpoint is initialized. Planner and Executor are not implemented yet.",
    )


@app.post("/runtime/runs/{run_id}/resume", response_model=RuntimeRunResponse)
async def resume_run(run_id: str) -> RuntimeRunResponse:
    return RuntimeRunResponse(run_id=run_id, status="ACCEPTED", message="Runtime resume endpoint is initialized.")


@app.post("/runtime/runs/{run_id}/cancel", response_model=RuntimeRunResponse)
async def cancel_run(run_id: str) -> RuntimeRunResponse:
    return RuntimeRunResponse(run_id=run_id, status="ACCEPTED", message="Runtime cancel endpoint is initialized.")
