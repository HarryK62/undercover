"""The context layer's files, read once as this is imported. Data governance owns them,
and each names the system it comes from, its owner and when it was last reviewed."""

import re
from pathlib import Path
from typing import Any, Literal, TypedDict

import yaml

HERE = Path(__file__).resolve().parent
DOCUMENTS = ("policy_wording", "claims_manual")
HEADING = re.compile(r"^## (?=\d+\. )", re.MULTILINE)

Document = Literal["policy_wording", "claims_manual"]


class Section(TypedDict):
    """One numbered section of a document."""

    document: str
    number: int
    title: str
    text: str


def read(file: str) -> str:
    return (HERE / file).read_text(encoding="utf-8")


def front_matter(document: str) -> dict[str, Any]:
    """What a document says about itself, between its first two lines of dashes."""
    return yaml.safe_load(read(f"{document}.md").split("---\n", 2)[1])


def split(document: str) -> list[Section]:
    """Split a document at its numbered headings. What comes before the first, its front
    matter included, is no part of a section."""
    return [
        Section(
            document=document,
            number=int(part.split(".", 1)[0]),
            title=part.split("\n", 1)[0].strip(),
            text=f"## {part.strip()}",
        )
        for part in HEADING.split(read(f"{document}.md"))[1:]
    ]


DICTIONARY = yaml.safe_load(read("data_dictionary.yaml"))
GLOSSARY = yaml.safe_load(read("glossary.yaml"))
PLANS = yaml.safe_load(read("plans.yaml"))
CLAIM_RULES = yaml.safe_load(read("claim_rules.yaml"))
REFERENCE_DATA = yaml.safe_load(read("reference_data.yaml"))
SECTIONS = [section for document in DOCUMENTS for section in split(document)]

SOURCES: dict[str, dict[str, str]] = {
    file: {"file": file, **content["source"]}
    for file, content in {
        "data_dictionary.yaml": DICTIONARY,
        "glossary.yaml": GLOSSARY,
        "plans.yaml": PLANS,
        "claim_rules.yaml": CLAIM_RULES,
        "reference_data.yaml": REFERENCE_DATA,
        **{f"{name}.md": front_matter(name) for name in DOCUMENTS},
    }.items()
}
