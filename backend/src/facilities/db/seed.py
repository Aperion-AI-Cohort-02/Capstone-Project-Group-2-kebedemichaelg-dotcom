"""Initialize fictional demo records explicitly, without live model calls."""
import os
from ..api.split_app import configure

def main():
    configure()
    os.environ["FACILITIES_GEMINI_DEMO"]="0"
    from ..api import application as service
    from .demo_data import seed_workflows
    from ..reporting.metrics import seed_budget
    from planned_contracts import seed_planned_contracts
    print("New contracts:",seed_planned_contracts())
    print("Budget fixture:",seed_budget())
    print("Invoice fixture:",seed_workflows(service)["status"])
    from .demo_spend import seed_spend_documents
    print("Read-only spend documents:",seed_spend_documents(service))
    from .demo_vendor_proposals import seed as seed_vendor_proposals
    seed_vendor_proposals()
    print("Fictional vendor proposal queue initialized.")

if __name__=="__main__":
    main()
