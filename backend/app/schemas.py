from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

PublicationType = Literal["people_events", "official_info", "analytics", "education_services"]
PUBLICATION_TYPES: tuple[PublicationType, ...] = ("people_events", "official_info", "analytics", "education_services")

PUBLICATION_LABELS: dict[str, str] = {
    "people_events": "События и люди",
    "official_info": "Официальная информация",
    "analytics": "Аналитика",
    "education_services": "Просвещение и сервисы",
}

SOURCE_LIMIT = 20000
FACT_LIMIT = 30
COMMENT_LIMIT = 1000


def _clean_list(values: list[str]) -> list[str]:
    return [value.strip() for value in values if value.strip()]


class SourceFields(BaseModel):
    publication_type: PublicationType
    source_text: str = Field(default="", max_length=SOURCE_LIMIT)
    prompt_comment: str = Field(default="", max_length=COMMENT_LIMIT)
    fact_fields: list[dict[str, str]] = Field(default_factory=list, max_length=FACT_LIMIT)

    @field_validator("source_text", "prompt_comment")
    @classmethod
    def strip_text(cls, value: str) -> str:
        return value.strip()


class MaterialInput(SourceFields):
    facts: list[str] = Field(min_length=1, max_length=FACT_LIMIT)
    corrections: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("facts")
    @classmethod
    def clean_facts(cls, value: list[str]) -> list[str]:
        facts = _clean_list(value)
        if not facts:
            raise ValueError("Одобрите хотя бы один факт")
        return facts

    @field_validator("corrections")
    @classmethod
    def clean_corrections(cls, value: list[str]) -> list[str]:
        corrections = _clean_list(value)
        if any(len(item) > COMMENT_LIMIT for item in corrections):
            raise ValueError(f"Правка длиннее {COMMENT_LIMIT} символов")
        return corrections


class Preparation(SourceFields):
    facts: list[str] = Field(default_factory=list, max_length=FACT_LIMIT)

    @field_validator("facts")
    @classmethod
    def clean_facts(cls, value: list[str]) -> list[str]:
        return _clean_list(value)


class FactsExtractIn(BaseModel):
    text: str = Field(min_length=10, max_length=SOURCE_LIMIT)


class ExtractedFact(BaseModel):
    text: str
    fields: dict[str, str] = Field(default_factory=dict)


class FactCandidate(ExtractedFact):
    verbatim: bool


class FactsExtractOut(BaseModel):
    facts: list[FactCandidate]
    source: Literal["model", "rules"]
    publication_type: PublicationType
    type_source: Literal["model", "rules"]


class ManualVersionIn(BaseModel):
    selected_title: str = Field(min_length=1, max_length=300)
    text: str = Field(min_length=1, max_length=SOURCE_LIMIT)


class SubmitIn(BaseModel):
    publish_at: datetime | None = None


class WarningOut(BaseModel):
    code: str
    message: str


class FactCheckOut(BaseModel):
    passed: bool
    issues: list[str]
    checker: str
    attempts: int


class VersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    number: int
    source: str
    title_variants: list[str]
    selected_title: str | None
    text: str
    warnings: list[WarningOut]
    fact_check: FactCheckOut | None
    model: str
    created_at: datetime


class MaterialOut(BaseModel):
    id: int
    title: str
    publication_type: str
    status: str
    created_at: datetime
    updated_at: datetime
    publish_at: datetime | None
    published_at: datetime | None
    photo_name: str | None
    input: MaterialInput | None
    preparation: Preparation | None
    latest_version: VersionOut | None
