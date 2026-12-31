"""Signed-not-open boxes from the quarterly supplemental (UE files it as HTML, not PDF)."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime

from bs4 import BeautifulSoup

from reit_sno.adapters.sec_item2_parser import clean, normalise_name, table_rows
from reit_sno.models import SnoBox

logger = logging.getLogger(__name__)

NOT_COMMENCED = re.compile(r"([^,]+?)\s*\(leases? not commenced\)", re.IGNORECASE)
VACATED = re.compile(r"(?:former|vacant|Redeveloping) (?!space)(.+?) (?:box|with)\b")
SQFT = re.compile(r"([\d,]{4,})\W{0,3}sf\b")
OPEN = re.compile(r"\(open\)", re.IGNORECASE)
NOT_A_LEASE = re.compile(r"self-storage", re.IGNORECASE)


@dataclass
class SupplementalDisclosure:
    boxes: list[SnoBox]
    not_commenced: dict[str, list[str]]
    pipeline_gross_rent_usd: float
    pipeline_rent_in_projects_usd: float
    project_yield: float
    excluded: list[str] = field(default_factory=list)


def is_new_pad(label: str) -> bool:
    """A building that does not exist yet: no vacant box to carry and no old roof."""
    return re.search(r"\bnew\b.*\bpads?\b", label, re.IGNORECASE) is not None


def _millions(pattern: str, text: str) -> float:
    return float(re.search(pattern, text).group(1)) * 1_000_000


def _thousands(text: str) -> float:
    return float(text.replace(",", "")) * 1_000


def _all_tenants_open(description: str) -> bool:
    """True only when every tenant in the list carries its own '(open)' mark."""
    parts = re.split(r"\) and |, ", description)
    return bool(OPEN.search(description)) and all(OPEN.search(p + ")") for p in parts) and " with " not in description


def _names_tenant(description: str, tenants: list[str]) -> bool:
    """Match on the tenant, so one open lease does not flag every project at the same center."""
    text = description.lower()
    return any(re.sub(r"^(one|two|three) ", "", t.lower()) in text for t in tenants)


def parse_ue_supplemental(html: str, source: str) -> SupplementalDisclosure:
    text = clean(BeautifulSoup(html, "lxml").get_text(" "))
    not_commenced: dict[str, list[str]] = {}
    boxes: list[SnoBox] = []
    excluded: list[str] = []
    in_projects = False
    stamp = re.search(r"REPOSITIONING PROJECTS\W+As of (\w+ \d{1,2}, \d{4})", text).group(1)
    disclosed_as_of = datetime.strptime(stamp, "%B %d, %Y").date()

    for row in table_rows(html):
        if row[0].startswith("Active Projects"):
            in_projects = True
        elif in_projects and row[0].startswith("Total"):
            in_projects = False
        elif in_projects and len(row) >= 5 and re.fullmatch(r"[1-4]Q\d{2}", row[3]):
            label, cost, incurred, target, description = normalise_name(row[0]), *row[1:5]
            if _all_tenants_open(description) or NOT_A_LEASE.search(description):
                excluded.append(f"{label}: {description}")
                continue
            vacated = VACATED.search(description)
            sizes = SQFT.findall(description)
            boxes.append(
                SnoBox(
                    ticker="UE",
                    property_name=normalise_name(re.sub(r"\s*\(Phase \w+\)", "", label)),
                    project_label=label,
                    anchor_box_label=description,
                    vacated_tenant=vacated.group(1) if vacated else None,
                    box_sqft=float(sizes[0].replace(",", "")) if len(sizes) == 1 else None,
                    estimated_gross_cost_usd=_thousands(cost),
                    incurred_cost_usd=_thousands(incurred),
                    target_stabilization_quarter=target,
                    lease_not_commenced_listed=False,
                    disclosed_as_of=disclosed_as_of,
                    source_attribution=source,
                )
            )
        elif len(row) >= 5 and "not commenced" in row[-1]:
            not_commenced[normalise_name(row[0])] = [t.strip() for t in NOT_COMMENCED.findall(row[-1])]

    listed = [
        box.model_copy(update={
            "lease_not_commenced_listed": _names_tenant(
                box.anchor_box_label, not_commenced.get(box.property_name, [])
            )
        })
        for box in boxes
    ]
    return SupplementalDisclosure(
        boxes=listed,
        not_commenced=not_commenced,
        pipeline_gross_rent_usd=_millions(r"incremental \$([\d.]+) million of future annual gross rent", text),
        pipeline_rent_in_projects_usd=_millions(r"Approximately \$([\d.]+) million of this amount pertains", text),
        project_yield=float(re.search(r"yield for total Active Projects is (\d+)%", text).group(1)) / 100,
        excluded=excluded,
    )
