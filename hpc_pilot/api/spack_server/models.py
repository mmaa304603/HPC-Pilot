"""Version one request validation and safe service errors."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

NAME = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}"


class ServiceError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class Concretization(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    profile_id: str = Field(pattern="^" + NAME + "$")
    root_specs: list[str] = Field(min_length=1, max_length=8)
    unify: Literal["true", "false", "when_possible"] = "when_possible"
    reuse: Literal["site_default", "fresh"] = "site_default"

    @field_validator("root_specs")
    @classmethod
    def specs(cls, values):
        # The pinned Spack parser performs semantic validation in the worker.
        # This intentionally supports a bounded subset: no files, URLs, flags,
        # quoted compiler arguments, newlines, or shell syntax.
        for value in values:
            if (
                not 1 <= len(value) <= 1024
                or not value[0].isalnum()
                or not re.fullmatch(r"[A-Za-z0-9_.@%+~^=,: -]+", value)
                or "--" in value
            ):
                raise ValueError("Unsupported spec syntax.")
        return values
