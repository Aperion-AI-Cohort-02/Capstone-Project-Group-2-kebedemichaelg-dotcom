"""Fictional Layout B provisioning, separate from access storage and sign-in."""
from fastapi import HTTPException

from .user_access import UserAccess
from .vendor_directory import VENDOR_DIRECTORY

DEMO_USERS = {
    "employee-a": ("employee", "FACILITIES_EMPLOYEE_A_PASSWORD"),
    "employee-b": ("employee", "FACILITIES_EMPLOYEE_B_PASSWORD"),
    "manager": ("manager", "FACILITIES_MANAGER_PASSWORD"),
}

def demo_staff_accounts(settings):
    passwords = [settings.get(key, "") for _, key in DEMO_USERS.values()]
    if any(len(password) < 12 for password in passwords) or len(set(passwords)) != len(DEMO_USERS):
        raise HTTPException(503, "Configure the local demo sign-ins first.")
    accounts = {name: (role, settings[key]) for name, (role, key) in DEMO_USERS.items()}
    second = settings.get("FACILITIES_SECOND_MANAGER_PASSWORD", "")
    if len(second) >= 12 and second not in passwords:
        accounts["manager-2"] = ("manager", second)
    return accounts


def provision_demo_access(path, settings):
    from ..api.split_app import require_demo_mode

    require_demo_mode()
    seeds = demo_staff_accounts(settings) if all(settings.get(key) for _, key in DEMO_USERS.values()) else {}
    admin = settings.get("FACILITIES_ADMIN_PASSWORD", "")
    if len(admin) >= 12 and admin not in {password for _, password in seeds.values()}:
        seeds["admin"] = ("admin", admin)
    access = UserAccess(path)
    finance=settings.get("FACILITIES_FINANCE_REVIEWER_PASSWORD","")
    # Optional distinct fictional identity. Never grant a pre-existing unrelated account.
    new_finance=bool(len(finance)>=12 and finance not in {password for _, password in seeds.values()}
                     and not any(row["username"]=="finance-reviewer" for row in access.list_access()))
    if new_finance:seeds["finance-reviewer"]=("employee",finance)
    hr = settings.get("FACILITIES_HR_PASSWORD", "")
    if len(hr) >= 15 and hr not in {password for _, password in seeds.values()}:
        seeds["hr-demo"] = ("hr", hr)
    access.bootstrap(seeds)
    if new_finance:access.seed_finance_reviewer("finance-reviewer")
    # Explicit demo grants. Action authorization queries the stored permission, never a username.
    duties = {"manager": "approve", "manager-2": "recommend"}
    access.seed_contract_draft_duties({name: duty for name, duty in duties.items() if name in seeds})
    access.add_vendor_companies(VENDOR_DIRECTORY)
    return access
