from pydantic import BaseModel

from app.services.demo import Case


class DemoBody(BaseModel):
    previous_run_id: str | None = None


class TryBody(BaseModel):
    case: Case
