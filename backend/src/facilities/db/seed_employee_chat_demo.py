"""Opt-in fictional Employee B tickets for an existing, isolated Layout B demo.

Invoke separately with --data-dir and --add-fictional-employee-b-tickets.
This is not part of normal seeding, app startup, or test defaults.
"""
from argparse import ArgumentParser
import os
from pathlib import Path


FIXTURES = (
    ("WO-PORTAL-DEMO-EMPLOYEE-B-ENTRANCE", "b", "building", "entrance",
     "Fictional Employee B practice: The main entrance door in Building B has a loose hinge."),
    ("WO-PORTAL-DEMO-EMPLOYEE-B-SINK", "c", "plumbing", "room-301",
     "Fictional Employee B practice: The sink faucet drips in Building C, Room 301."),
)


def seed_employee_b(service):
    """Make no changes to a pre-existing ticket, including a changed demo ticket."""
    from facilities_catalog import validate_choice

    added = []
    for ident, building, category, asset, description in FIXTURES:
        if service._status_of(ident) != "not_found":
            continue
        location = validate_choice(building, category, asset)
        if not location:
            raise RuntimeError(f"Unsupported fictional demo location: {building}/{category}/{asset}.")
        result = service.graph.invoke({
            "work_order_id": ident,
            "employee_request": description,
            "portal_owner": "employee-b",
            "facility_category": category,
            "facility_location": location[0],
            "facility_building": building,
            "facility_asset_id": asset,
        }, service._config(ident))
        if "__interrupt__" not in result:
            raise RuntimeError(f"Fictional demo ticket {ident} did not pause for employee-request review.")
        added.append(ident)
    return added


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True, help="Existing isolated Layout B data directory.")
    parser.add_argument("--add-fictional-employee-b-tickets", action="store_true", required=True)
    options = parser.parse_args()
    directory = options.data_dir.resolve()
    if not (directory / "tickets.sqlite").is_file():
        parser.error("The selected directory does not contain an existing Layout B ticket database.")
    from ..api.split_app import configure
    configure(directory)
    os.environ.update(FACILITIES_GEMINI_DEMO="0", FACILITIES_ADVISOR_CHAT_GEMINI="0")
    from ..api import application as service
    added = seed_employee_b(service)
    print("Added fictional Employee B tickets:", ", ".join(added) if added else "none (already present).")


if __name__ == "__main__":
    main()
