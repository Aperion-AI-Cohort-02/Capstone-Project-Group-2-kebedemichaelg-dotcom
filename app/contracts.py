"""Parse contract documents into citable clauses and filter what is in effect.

Contract files (data/contracts/*.md) have a front-matter block and one heading
per clause: "## §4 Title" or "### §4.1 Title". An amendment clause names the
section it replaces with a line "Supersedes: §5.2".

The contract specialist should retrieve only from `clauses_in_effect(...)`, so
an expired or superseded clause is never cited as current (#12), and only for
the right site and vendor (#21).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path

HEADING = re.compile(r"^(#{2,3}) (§[A-Z]?\d+(?:\.\d+)*) (.+)$")
SUPERSEDES = re.compile(r"^Supersedes: (§[\d.]+)\s*$")


class ContractError(ValueError):
    pass


@dataclass(frozen=True)
class Clause:
    clause_id: str  # citation: "<doc_id> <section>"
    doc_id: str
    contract_id: str
    vendor_id: str
    site_id: str
    section: str
    title: str
    text: str
    effective_from: date
    effective_to: date | None
    source_doc: str
    supersedes: str | None = None  # section in the same contract that this clause replaces
    superseded_by: str | None = None  # clause_id that replaces this one
    superseded_from: date | None = None


def _front_matter(lines: list[str], path: Path) -> tuple[dict[str, str], list[str]]:
    if not lines or lines[0].strip() != "---":
        raise ContractError(f"{path}: missing front matter")
    end = lines.index("---", 1)
    meta = {}
    for line in lines[1:end]:
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()
    for required in ("doc_id", "contract_id", "vendor_id", "site_id", "effective_from"):
        if not meta.get(required):
            raise ContractError(f"{path}: front matter missing {required}")
    return meta, lines[end + 1:]


def parse_contract(path: Path, source_name: str | None = None) -> list[Clause]:
    lines = path.read_text(encoding="utf-8").splitlines()
    meta, body = _front_matter([line.rstrip() for line in lines], path)
    eff_from = date.fromisoformat(meta["effective_from"])
    eff_to = date.fromisoformat(meta["effective_to"]) if meta.get("effective_to") else None

    clauses: list[Clause] = []
    current: dict | None = None

    def flush() -> None:
        if current is None:
            return
        text = "\n".join(current["lines"]).strip()
        if text:  # a heading with only subsections has no text of its own
            clauses.append(Clause(
                clause_id=f"{meta['doc_id']} {current['section']}",
                doc_id=meta["doc_id"], contract_id=meta["contract_id"],
                vendor_id=meta["vendor_id"], site_id=meta["site_id"],
                section=current["section"], title=current["title"], text=text,
                effective_from=eff_from, effective_to=eff_to,
                source_doc=source_name or path.as_posix(), supersedes=current["supersedes"],
            ))

    for line in body:
        m = HEADING.match(line)
        if m:
            flush()
            current = {"section": m.group(2), "title": m.group(3), "lines": [], "supersedes": None}
            continue
        if current is None:
            continue  # preamble before the first clause
        s = SUPERSEDES.match(line)
        if s:
            current["supersedes"] = s.group(1)
        else:
            current["lines"].append(line)
    flush()

    ids = [c.clause_id for c in clauses]
    if len(ids) != len(set(ids)):
        raise ContractError(f"{path}: duplicate clause sections")
    return clauses


def load_contracts(directory: Path, relative_to: Path | None = None) -> list[Clause]:
    """Parse every contract file and link amendment clauses to the clauses they replace."""
    clauses: list[Clause] = []
    for path in sorted(directory.glob("*.md")):
        name = path.relative_to(relative_to).as_posix() if relative_to else path.as_posix()
        clauses.extend(parse_contract(path, name))

    by_section = {(c.contract_id, c.section): c for c in clauses if c.supersedes is None}
    for amendment in [c for c in clauses if c.supersedes]:
        key = (amendment.contract_id, amendment.supersedes)
        original = by_section.get(key)
        if original is None:
            raise ContractError(f"{amendment.clause_id} supersedes unknown section {amendment.supersedes}")
        by_section[key] = replace(original, superseded_by=amendment.clause_id,
                                  superseded_from=amendment.effective_from)

    linked = {c.clause_id: c for c in by_section.values()}
    return [linked.get(c.clause_id, c) for c in clauses]


def clauses_in_effect(
    clauses: Iterable[Clause],
    on: date,
    site_id: str | None = None,
    vendor_id: str | None = None,
) -> list[Clause]:
    """Clauses that apply on a date, for a site and vendor. Superseded clauses drop out."""
    result = []
    for c in clauses:
        if site_id is not None and c.site_id != site_id:
            continue
        if vendor_id is not None and c.vendor_id != vendor_id:
            continue
        if on < c.effective_from or (c.effective_to is not None and on > c.effective_to):
            continue
        if c.superseded_from is not None and on >= c.superseded_from:
            continue
        result.append(c)
    return result
