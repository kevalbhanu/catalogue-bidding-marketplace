import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator

NAME_MAX = 100
SLUG_MAX = 120


class CategoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=NAME_MAX)
    slug: str | None = Field(default=None, min_length=1, max_length=SLUG_MAX)
    description: str | None = Field(default=None, max_length=2000)
    is_active: bool = True


class CategoryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX)
    slug: str | None = Field(default=None, min_length=1, max_length=SLUG_MAX)
    description: str | None = Field(default=None, max_length=2000)
    is_active: bool | None = None

    @model_validator(mode="after")
    def _required_fields_not_null(self) -> "CategoryUpdate":
        for field in ("name", "slug", "is_active"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} must not be null")
        return self


class CategoryPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    description: str | None


class CategoryAdmin(CategoryPublic):
    is_active: bool
    created_at: datetime
    updated_at: datetime


class CategoryRef(BaseModel):
    """Compact category embedded in product responses (also for inactive categories)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
