"""Actual manager screen forecast guard with one current fictional invoice."""
from test_offline_invoice_review_http import main as seed_via_screen,app,click,setval
def main():
    seed_via_screen()
    at,api=app("manager","FACILITIES_MANAGER_PASSWORD")
    setval(at,"selectbox","Forecast service scope","hvac")
    setval(at,"selectbox","Next full months",3)
    click(at,"Calculate spending scenario")
    result=api.offline_invoice_forecast(3,"hvac")
    assert result["status"]=="insufficient_history" and result["scenario_cents"] is None and result["known_open_commitment_cents"]==0
    assert any("No forecast amount" in x.value for x in at.warning)
    assert not any("Illustrative scenario" in x.label for x in at.metric)
    reply=api.ask(None,"Forecast HVAC costs for the coming quarter","auto",False,[])
    assert reply["forecast"]["scenario_cents"] is None and "can't give a reliable spending forecast" in reply["reply"]
    api.close()
    print("PASS actual portal and manager chat: one current invoice does not create a forecast; no unsupported amount displayed.")
if __name__=="__main__":main()
