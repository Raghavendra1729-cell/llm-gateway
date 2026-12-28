from pydantic import BaseModel

from app.services.demo import Case


class TryBody(BaseModel):
    case: Case
