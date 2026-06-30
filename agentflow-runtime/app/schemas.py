from pydantic import BaseModel


class RuntimeRunResponse(BaseModel):
    run_id: str
    status: str
    message: str
