"""Offline, deterministic boundary check: identical saved status in short and long chats."""
from contextlib import ExitStack
import json
import os
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch
from fastapi.testclient import TestClient
from backend.src.facilities.agents.context_budget import bounded_turns, bounded_questions, TURN_BYTES, QUESTION_BYTES


def main():
    with TemporaryDirectory() as data, ExitStack() as stack:
        os.environ.update(FACILITIES_RUNTIME_MODE="demo", FACILITIES_SPLIT_DATA_DIR=data,
            FACILITIES_FRONTEND_KEY="fictional-context-budget-test-key",
            FACILITIES_ADVISOR_CHAT_GEMINI="1", FACILITIES_GEMINI_DEMO="0",
            FACILITIES_EMPLOYEE_A_PASSWORD="synthetic-employee-a",
            FACILITIES_EMPLOYEE_B_PASSWORD="synthetic-employee-b",
            FACILITIES_MANAGER_PASSWORD="synthetic-manager-001")
        from backend.src.facilities.api.split_app import create_app
        app=create_app()
        from backend.src.facilities.api.application import graph
        stack.callback(graph.checkpointer.conn.close)
        c=stack.enter_context(TestClient(app,headers={"X-Facilities-Frontend-Key":os.environ["FACILITIES_FRONTEND_KEY"]}))
        p="/portal/api/"
        assert c.post(p+"session",json={"username":"employee-a","password":"synthetic-employee-a"}).status_code==200
        saved=c.post(p+"tickets",json={"building":"a","category":"hvac","location_id":"ahu-204",
                                      "description":"The HVAC air handler is blowing warm air."})
        assert saved.status_code==201,saved.text
        ticket=saved.json()["id"]
        path=p+"tickets/"+ticket+"/chat"
        short=[{"speaker":"user","text":"Please check my submitted request."},
               {"speaker":"assistant","text":"Which request should I look up?"}]
        short_history=["Please check my submitted request."]
        long=[{"speaker":"user","text":("Background turn "+str(i)+" ")*30} for i in range(18)]+short
        long_history=[("Background question "+str(i)+" ")*18 for i in range(36)]+short_history
        question="Is it fixed yet?"
        with patch("gemini_contract._explain",side_effect=AssertionError("No remote call expected")):
            baseline=c.post(path,json={"message":question}).json()
        assert baseline["ticket_context"]==ticket,baseline
        for label,turns,history in (("short",short,short_history),("long",long,long_history)):
            with patch("gemini_contract._explain",side_effect=["status","0"]) as model:
                start=perf_counter()
                response=c.post(path,json={"message":question,"use_gemini":True,"conversation":turns,"history":history})
                elapsed=perf_counter()-start
                assert response.status_code==200,response.text
                got=response.json()
                assert got["ticket_context"]==ticket and got["reply"]==baseline["reply"],(got,baseline)
                context=json.loads(model.call_args_list[0].args[0])
                assert context["message"]==question and context["visible_conversation"][-2:]==short,context
                assert len(context["visible_conversation"])<=6 and len(context["earlier_questions"])<=4
                assert len(json.dumps(context["visible_conversation"],ensure_ascii=False).encode())<=TURN_BYTES
                assert len(json.dumps(context["earlier_questions"],ensure_ascii=False).encode())<=QUESTION_BYTES
                assert "Background turn 0 " not in json.dumps(context)
                prompt_bytes=len(model.call_args_list[0].args[0].encode())
                print(f"PASS {label}: {prompt_bytes} bytes in model-input JSON, {elapsed*1000:.1f} ms offline; same verified status.")
        wide=[{"speaker":"assistant","text":"é漢😊"*165}]*20
        assert len(json.dumps(bounded_turns(wide),ensure_ascii=False).encode())<=TURN_BYTES
        assert len(json.dumps(bounded_questions(["é漢😊"*165]*20),ensure_ascii=False).encode())<=QUESTION_BYTES


if __name__=="__main__":
    main()
