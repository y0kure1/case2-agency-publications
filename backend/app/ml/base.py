from dataclasses import dataclass
from typing import Protocol

from ..checks import FactCheck
from ..schemas import ExtractedFact, MaterialInput, PublicationType


class MlError(Exception):
    """Ошибка обращения к ML-сервису."""


@dataclass(frozen=True)
class MlResult:
    title_variants: list[str]
    text: str
    model: str


class MlClient(Protocol):
    provider: str
    model: str

    def classify(self, text: str) -> PublicationType: ...

    def extract_facts(self, text: str, publication_type: PublicationType) -> list[str] | list[ExtractedFact]: ...

    def generate(self, data: MaterialInput, feedback: list[str]) -> MlResult: ...

    def judge(self, data: MaterialInput, texts: list[str]) -> FactCheck: ...


__all__ = ["FactCheck", "MlClient", "MlError", "MlResult"]
