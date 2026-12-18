"""Typed internal quality commands and scoped evidence references."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, Field

from telegram_work_bot.materials.planning_schemas import Input, Label, Note, Quantity

CheckName = Literal[
    "design",
    "specification",
    "manufacturer",
    "model",
    "marking",
    "quantity",
    "completeness",
    "visual",
    "storage_conditions",
]
Party = Literal["contractor", "customer"]


class Profile(Input):
    source: Note
    required_checks: set[CheckName] | None = None
    required_documents: set[Label] | None = Field(default=None, max_length=24)
    instrumental_required: bool | None = None
    customer_required: bool | None = None


class Assign(Input):
    kind: Literal["assign"]
    party: Party
    assignee_id: UUID
    reason: Note


class Observation(Input):
    passed: bool
    reference: Note


class EvidenceLink(Input):
    reference: Label
    provenance: Literal["ORIGINAL", "COPY", "EXTERNAL_ORIGINAL"]
    source: Label
    receipt_index: int | None = Field(default=None, ge=0, lt=32)


class DocumentObservation(Input):
    passed: bool
    evidence: EvidenceLink


class Instrumental(Input):
    passed: bool
    method: Label
    results: Note
    protocol: Label


class Documents(Input):
    kind: Literal["documents"]
    subject_id: UUID
    profile_id: UUID
    documents: dict[Label, DocumentObservation] = Field(max_length=32)


class Customer(Input):
    kind: Literal["customer"]
    subject_id: UUID
    profile_id: UUID
    quantity: Quantity
    verification: DocumentObservation


class Nonconformity(Input):
    defect: Note
    requirement: Label
    responsible_party: Label
    corrective_action: Note
    deadline: AwareDatetime
    evidence: EvidenceLink


class Decide(Input):
    kind: Literal["decide"]
    subject_id: UUID
    profile_id: UUID
    quantity: Quantity
    disposition: Literal["APPROVED", "HOLD", "REJECTED"]
    occurred_at: AwareDatetime
    reason: Note
    checks: dict[CheckName, Observation] = Field(default_factory=dict)
    instrumental: Instrumental | None = None
    evidence: list[EvidenceLink] = Field(min_length=1, max_length=24)
    photographs: list[EvidenceLink] = Field(default_factory=list, max_length=24)
    nonconformity: Nonconformity | None = None


class Resolve(Input):
    kind: Literal["resolve"]
    nonconformity_id: UUID
    evidence: EvidenceLink
    reason: Note


Action = Annotated[Assign | Documents | Customer | Decide | Resolve, Field(discriminator="kind")]
