"""Pydantic models. Keep in sync with packages/shared/src/index.ts."""

from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: Literal["ok"]
    version: str
