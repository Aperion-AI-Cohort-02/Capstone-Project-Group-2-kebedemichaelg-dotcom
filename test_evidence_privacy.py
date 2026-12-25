"""Controlled evidence privacy checks; no actual credentials or private records."""
import json, os, sqlite3
from base64 import b64encode, b64decode
from contextlib import ExitStack, closing
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from fastapi.testclient import TestClient
from PIL import Image, PngImagePlugin

def main():
    secret = "FICTIONAL-PRIVACY-CANARY-123456"
    metadata = "FICTIONAL-PHOTO-METADATA-CANARY"
    private = "password: " + secret
    with TemporaryDirectory() as data, ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ,{
            "FACILITIES_RUNTIME_MODE":"demo","FACILITIES_SPLIT_DATA_DIR":data,
            "FACILITIES_FRONTEND_KEY":"fictional-evidence-only-transport",
            "FACILITIES_SIMULATED_TICKET_NOTICES":"1","FACILITIES_GEMINI_DEMO":"0",
            "FACILITIES_ADVISOR_CHAT_GEMINI":"0","FACILITIES_GMAIL_TEST_INTAKE":"0",
            "FACILITIES_GMAIL_AUTO_INTAKE":"0","LANGSMITH_TRACING":"false","LANGCHAIN_TRACING_V2":"false",
            "FACILITIES_EMPLOYEE_A_PASSWORD":"fictional-evidence-employee-a",
            "FACILITIES_EMPLOYEE_B_PASSWORD":"fictional-evidence-employee-b",
            "FACILITIES_MANAGER_PASSWORD":"fictional-evidence-manager",
            "FACILITIES_SECOND_MANAGER_PASSWORD":"fictional-evidence-reviewer",
            "FACILITIES_ADMIN_PASSWORD":"fictional-evidence-admin",
        },clear=True))
        from backend.src.facilities.api.split_app import configure,create_app
        configure()
        from backend.src.facilities.api.application import graph
        from backend.src.facilities.db.demo_spend import _pdf
        from backend.src.facilities.db.offline_vendor_outbox import OfflineVendorOutbox
        stack.callback(graph.checkpointer.conn.close)
        app=create_app()
        headers={"X-Facilities-Frontend-Key":os.environ["FACILITIES_FRONTEND_KEY"]}
        p="/portal/api/";q=p+"vendor-intake"
        stack.enter_context(TestClient(app,headers=headers))
        def require(r,code):
            assert r.status_code==code,(r.status_code,code)
            assert secret not in r.text and metadata not in r.text
            return r.json()
        def sign(user,key):
            c=TestClient(app,headers=headers);stack.callback(c.close)
            require(c.post(p+"session",json={"username":user,"password":os.environ[key]}),200)
            return c
        owner=sign("employee-a","FACILITIES_EMPLOYEE_A_PASSWORD")
        other=sign("employee-b","FACILITIES_EMPLOYEE_B_PASSWORD")
        mgr=sign("manager","FACILITIES_MANAGER_PASSWORD")
        assistant=sign("manager-2","FACILITIES_SECOND_MANAGER_PASSWORD")
        admin=sign("admin","FACILITIES_ADMIN_PASSWORD")
        anonymous=TestClient(app,headers=headers);stack.callback(anonymous.close)
        # The default FastAPI 422 would echo invalid input: never expose its value or arbitrary key.
        invalid=anonymous.post(p+"session",json={"username":"employee-a","password":{"value":secret}})
        require(invalid,401)
        base={"building":"a","category":"hvac","location_id":"ahu-204","description":"Fictional Room 204 HVAC too hot."}
        baseline=len(require(owner.get(p+"tickets"),200)["tickets"])
        require(owner.post(p+"tickets",json=base|{"description":base["description"]+" "+private}),422)
        assert len(require(owner.get(p+"tickets"),200)["tickets"])==baseline
        # Internal photo: metadata erased, genuine image retained only for authorized owner and managers.
        stream=BytesIO(); info=PngImagePlugin.PngInfo();info.add_text("Comment",metadata)
        Image.new("RGB",(40,30),(30,120,180)).save(stream,"PNG",pnginfo=info)
        raw=stream.getvalue(); assert metadata.encode() in raw
        ticket=require(owner.post(p+"tickets",json=base|{"photo_base64":b64encode(raw).decode()}),201)["id"]
        photo=p+"tickets/"+ticket+"/photo"
        require(other.get(photo,params={"content":True}),404)
        require(admin.get(photo,params={"content":True}),403)
        require(anonymous.get(photo,params={"content":True}),401)
        assert "content" not in require(owner.get(photo),200)["photo"]
        for staff in (owner,mgr,assistant):
            reply=staff.get(photo,params={"content":True})
            assert reply.headers["cache-control"]=="no-store"
            saved=b64decode(require(reply,200)["photo"]["content"])
            assert metadata.encode() not in saved and saved.startswith(b"\xff\xd8")
        snapshot=graph.get_state({"configurable":{"thread_id":ticket}}).values
        assert b64encode(raw).decode() not in json.dumps(snapshot,default=str)
        assert b64encode(saved).decode() not in json.dumps(snapshot,default=str)
        # An external notice cannot attach a ticket photo or carry labeled secrets or private contacts.
        email="vendor-a@example.invalid";vendor="DEMO-MECHANICAL"
        contact=dict(vendor_id=vendor,email=email,active=True,revision=0,verified_ref="FICTIONAL-VERIFICATION",
                     reason="Explicit fictional intake permission.")
        require(admin.post(p+"admin/vendor-intake-access",json=contact),200)
        require(mgr.post(q+"/threads",json=dict(thread_id="PRIVACY-THREAD",ticket_id=ticket,vendor_id=vendor,
                    email=email,reason="Verified fictional thread.")),200)
        intake=OfflineVendorOutbox(os.environ["FACILITIES_USER_ACCESS_DB"])
        def ingest(label,body,pdf):
            return intake.ingest_offline(message_id=label,claimed_sender=email,authenticated_sender=email,
                thread_id="PRIVACY-THREAD",claimed_ticket=ticket,subject="Fictional quote "+label,
                body=body,filename="quote.pdf",mime="application/pdf",blob=pdf)
        normal=_pdf(["Fictional quote.","No work authorized."])
        assert ingest("HOLD-TEXT",private,normal)["status"]=="hold_sensitive"
        assert ingest("HOLD-PDF","Review fictional quote.",_pdf([private]))["status"]=="hold_sensitive"
        require(mgr.get(q+"/HOLD-PDF/document"),409)
        require(other.get(q),403);require(other.get(q+"/HOLD-TEXT/document"),403)
        assert ingest("SAFE","Review fictional document.",normal)["status"]=="pending_review"
        payload=dict(expected_revision=None,scope="Fictional diagnosis only",recipient=email,amount_cents=12000,
                     reason="Review minimum work scope.")
        route=q+"/SAFE/draft"
        require(assistant.post(route,json=payload|{"scope":"Diagnosis "+private}),422)
        require(assistant.post(route,json=payload|{"scope":"Contact employee@example.invalid for the diagnosis."}),422)
        require(assistant.post(route,json=payload|{"reason":private}),422)
        require(assistant.post(route,json=payload|{"photo_base64":b64encode(raw).decode()}),422)
        require(assistant.post(route,json=payload|{secret:"unrecognized field"}),422)
        rev=require(assistant.post(route,json=payload),200)["revision"]
        vote=dict(revision=rev,confirmed=True,reason="Reviewed minimum scope.")
        require(assistant.post(q+"/SAFE/decision",json=vote|{"action":"recommend"}),200)
        require(mgr.post(q+"/SAFE/decision",json=vote|{"action":"approve"}),200)
        require(mgr.post(q+"/SAFE/queue-action",json=vote|{"reason":private}),422)
        action=require(mgr.post(q+"/SAFE/queue-action",json=vote),200)
        assert action["scope"]==payload["scope"]
        assert not any(k in action for k in ("photo","photo_base64","attachment","document","body","description"))
        assert b64encode(raw).decode() not in json.dumps(action)
        require(mgr.post(q+"/outbox/"+action["action_id"]+"/simulate",json=vote|{"expected_attempt":0,"outcome":"success"}),200)
        require(other.get(q+"/outbox"),403)
        rows=require(mgr.get(q),200)["messages"]
        assert all(row["body"] is None and row["document_sha"] is None and row["draft"] is None
                   for row in rows if row["status"]=="hold_sensitive")
        # Check persisted bytes, including database journals, for the rejected synthetic values.
        for path in Path(data).rglob("*"):
            if path.is_file():
                content=path.read_bytes()
                assert secret.encode() not in content and metadata.encode() not in content, path.name
        print("PASS: private photo role boundary, metadata removal, no attachment in vendor action, held secret evidence, safe validation errors, no synthetic canary persisted.")

if __name__=="__main__":
    main()
