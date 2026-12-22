"""Authentication domain.

Keep package import lightweight: model imports and Alembic must not pull in
the FastAPI router and its OpenAPI/Pydantic graph just to register SQLAlchemy
metadata. ``from app.modules.auth import router`` remains supported lazily.
"""
from __future__ import annotations

from typing import Any

__all__ = ["router"]


def __getattr__(name: str) -> Any:
    if name == "router":
        from .router import router

        return router
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
