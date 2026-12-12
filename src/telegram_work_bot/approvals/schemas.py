"""Strict service commands; authorization and transitions remain server-side."""

from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from telegram_work_bot.work_reports.schemas import Command, DraftValues, Quantity


class StepCommand(Command):
    expected_target_version: int = Field(ge=1)
    expected_route_version: int = Field(ge=1)
    expected_step_version: int = Field(ge=1)


class ReassignCommand(StepCommand):
    assignee_id: UUID
    comment: str = Field(min_length=1, max_length=10000)


class DecisionCommand(StepCommand):
    action: Literal["APPROVE", "PARTIAL_APPROVE", "REVISION_REQUIRED", "REJECT"]
    approved_quantity: Quantity | None = None
    comment: str | None = Field(default=None, min_length=1, max_length=10000)
    accept_overplan: bool = False


class CorrectionCommand(DraftValues):
    expected_target_version: int = Field(ge=1)
    expected_effective_state: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    reason: str = Field(min_length=1, max_length=10000)


class CorrectionSubmitCommand(Command):
    expected_version: int = Field(ge=1)
    duplicate_acknowledgement: str | None = Field(default=None, min_length=64, max_length=64)


class TemplateStepCommand(Command):
    required_role_id: UUID
    step_kind: Literal["NORMAL", "OVERPLAN"] = "NORMAL"


class TemplateCreateCommand(Command):
    project_id: UUID
    object_id: UUID | None = None
    route_kind: Literal["NORMAL", "OVERPLAN", "CORRECTION"]
    steps: list[TemplateStepCommand] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def validate_step_kinds(self) -> Self:
        kinds = [step.step_kind for step in self.steps]
        if self.route_kind == "OVERPLAN":
            if kinds[0] != "OVERPLAN" or any(kind != "NORMAL" for kind in kinds[1:]):
                raise ValueError("OVERPLAN templates require one leading OVERPLAN step")
        elif any(kind != "NORMAL" for kind in kinds):
            raise ValueError("Only OVERPLAN templates may contain an OVERPLAN step")
        return self


class TemplateVersionCommand(Command):
    expected_lock_version: int = Field(ge=1)
    steps: list[TemplateStepCommand] = Field(min_length=1, max_length=20)


class TemplateActivateCommand(Command):
    expected_lock_version: int = Field(ge=1)
