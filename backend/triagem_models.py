"""Contratos de entrada e regras de valores da Triagem."""
from datetime import date
import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, HttpUrl, StringConstraints

Phase = Literal["selecao", "checklist", "analise", "comparativo", "lancamento"]
Category = Literal["edital", "checklist", "analise", "comparativo"]
ValueState = Literal["informado", "nao_informado", "sigiloso"]
Cents = Annotated[int, Field(strict=True, ge=0, le=1_000_000_000_000)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=240)]
Number = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=8000)]
Order = Annotated[int, Field(ge=0, le=1_000_000)]
Time = Annotated[str, Field(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")]


def calendar_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Use uma data no formato AAAA-MM-DD.")
    return date.fromisoformat(value)


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OpportunityPatch(Input):
    portal_id: UUID | None = None
    modalidade_id: UUID | None = None
    orgao: Name | None = None
    objeto: Description | None = None
    pregao: Number | None = None
    external_id: Number | None = None
    data_disputa: Annotated[date, BeforeValidator(calendar_date)] | None = None
    hora: Time | None = None
    itens: Notes = ""
    observacao: Notes = ""
    classificacao_id: UUID | None = None
    estimated_cents: Cents | None = None
    value_state: ValueState = "nao_informado"


class OpportunityFields(OpportunityPatch):
    portal_id: UUID
    orgao: Name
    objeto: Description


class Links(Input):
    portal_url: HttpUrl | None = None
    pncp_url: HttpUrl | None = None
    drive_url: HttpUrl | None = None


class LotPatch(Input):
    tipo: Literal["lote", "item"] = "lote"
    numero: Number | None = None
    descricao: Description | None = None
    estimated_cents: Cents | None = None
    value_state: ValueState = "nao_informado"
    selected: bool = False
    observacao: Notes = ""
    ordem: Order = 0


class LotInput(LotPatch):
    numero: Number
    descricao: Description


class DocumentInput(Input):
    categoria: Category
    nome: Name | None = None
    url: HttpUrl | None = None
    file_id: UUID | None = None


class LotEdit(Input):
    id: UUID
    changes: LotPatch


class DocumentEdit(Input):
    id: UUID
    replacement: DocumentInput


class OpportunityCreate(OpportunityFields):
    links: Links = Field(default_factory=Links)
    lots: list[LotInput] = Field(default_factory=list, max_length=300)
    documents: list[DocumentInput] = Field(default_factory=list, max_length=100)


class OpportunityEdit(Input):
    fields: OpportunityPatch = Field(default_factory=OpportunityPatch)
    links: Links = Field(default_factory=Links)
    add_lots: list[LotInput] = Field(default_factory=list, max_length=300)
    edit_lots: list[LotEdit] = Field(default_factory=list, max_length=300)
    remove_lots: list[UUID] = Field(default_factory=list, max_length=300)
    add_documents: list[DocumentInput] = Field(default_factory=list, max_length=100)
    replace_documents: list[DocumentEdit] = Field(default_factory=list, max_length=100)
    remove_documents: list[UUID] = Field(default_factory=list, max_length=100)


class Move(Input):
    phase: Phase


class Archive(Input):
    archived: bool


class Selection(Input):
    lot_ids: list[UUID] = Field(min_length=1, max_length=300)
    selected: bool


class Classification(Input):
    nome: Name
    cor: Annotated[str, Field(pattern=r"^#[a-fA-F0-9]{6}$")]
    ordem: Order = 0
    ativo: bool = True


class ValueSummary(BaseModel):
    count: int
    known_cents: int | None
    unknown_count: int
    confidential_count: int


class LotOutput(BaseModel):
    id: UUID
    tipo: Literal["lote", "item"]
    numero: str
    descricao: str
    estimated_cents: Cents | None
    value_state: ValueState
    selected: bool
    observacao: str
    ordem: int
    created_at: str
    updated_at: str


class DocumentOutput(BaseModel):
    id: UUID
    categoria: Category
    nome: str | None = None
    url: str | None = None
    file_id: UUID | None = None
    content_type: str | None = None
    size: int | None = None
    updated_at: str


class LaunchLink(BaseModel):
    bid_id: str
    at: str
    actor_id: str


class OpportunityOutput(BaseModel):
    id: UUID
    phase: Phase
    revision: int
    portal_id: UUID
    portal_nome: str
    modalidade_id: UUID | None = None
    modalidade_nome: str | None = None
    orgao: str
    objeto: str
    pregao: str | None
    external_id: str | None
    data_disputa: date | None
    hora: Time | None
    itens: str
    observacao: str
    classificacao_id: UUID | None
    estimated_cents: Cents | None
    value_state: ValueState
    portal_url: str | None = None
    pncp_url: str | None = None
    drive_url: str | None = None
    created_by: str
    created_at: str
    updated_by: str
    updated_at: str
    archived_at: str | None
    archive_reason: Literal["descartada", "lancada"] | None = None
    launch: LaunchLink | None = None
    lots: list[LotOutput]
    documents: list[DocumentOutput]
    lot_values: ValueSummary
    selected_values: ValueSummary


def summarize_values(records):
    records = list(records)
    known = [record["estimated_cents"] for record in records if record["value_state"] == "informado"]
    confidential = sum(record["value_state"] == "sigiloso" for record in records)
    return {
        "count": len(records),
        "known_cents": sum(known) if known else None,
        "unknown_count": len(records) - len(known),
        "confidential_count": confidential,
    }
