"""Documentary-only inspection journal commands."""

from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from telegram_work_bot.materials.planning_schemas import Input, Label, Note

JournalProfile = Literal[
    "SP_543_2024_APPENDIX_G", "GOST_24297_2013_APPENDIX_A", "INTERNAL_EXTENDED"
]


class FieldValue(Input):
    state: Literal["KNOWN", "UNKNOWN", "MISSING", "NOT_APPLICABLE"]
    text: Note | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        if (self.state == "KNOWN") != (self.text is not None):
            raise ValueError("A known value requires text; other states must be explicit")
        return self


class DocumentaryFields(Input):
    construction_organization: FieldValue | None = None
    document_reference: FieldValue | None = None
    vehicle: FieldValue | None = None
    packaging: FieldValue | None = None
    mass: FieldValue | None = None
    manufacturing_date: FieldValue | None = None
    sampling_place: FieldValue | None = None
    sampling_date: FieldValue | None = None
    journal_opened: FieldValue | None = None
    journal_closed: FieldValue | None = None
    remarks: FieldValue | None = None


class CreateEntry(Input):
    inspection_id: UUID
    profile: JournalProfile = "SP_543_2024_APPENDIX_G"
    fields: DocumentaryFields = Field(default_factory=DocumentaryFields)


class ReviseEntry(Input):
    operation: Literal["edit", "submit", "request_correction", "request_annulment"]
    version: Annotated[int, Field(gt=0)]
    fields: DocumentaryFields = Field(default_factory=DocumentaryFields)
    reason: Note
    evidence: Label


class ReviewEntry(Input):
    operation: Literal["approve", "reject", "cancel"]
    version: Annotated[int, Field(gt=0)]
    reason: Note
    evidence: Label
