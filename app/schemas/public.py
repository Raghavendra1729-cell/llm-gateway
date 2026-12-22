from pydantic import BaseModel


class DemoBody(BaseModel):
    previous_run_id: str | None = None
