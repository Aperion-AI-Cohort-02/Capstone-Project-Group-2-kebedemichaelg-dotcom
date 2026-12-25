"""Screen rendering checks of both forecast outcomes; fake API only."""
from test_offline_invoice_review import InvoiceFake
import test_offline_invoice_review as invoice_test
from datetime import date
import unittest

class ForecastFake(InvoiceFake):
    def __init__(self,positive):
        super().__init__("approve","recommended")
        self.positive=positive
    def offline_invoice_ledger(self):
        return super().offline_invoice_ledger()|{"classified_net_cents":{},"unclassified_net_cents":0}
    def offline_invoice_followups(self):return []
    def offline_invoice_forecast(self,horizon,category):
        self.calls.append(("forecast",horizon,category))
        rows=[{"month":f"2026-{m:02d}","net_cents":10000*m if self.positive or m==6 else None,
               "positive_work_orders":1 if self.positive or m==6 else 0} for m in range(1,7)]
        return {"status":"illustrative_scenario" if self.positive else "insufficient_history",
                "scenario_cents":105000 if self.positive else None,"known_open_commitment_cents":40000,
                "observed_low_scenario_cents":30000 if self.positive else None,
                "observed_high_scenario_cents":180000 if self.positive else None,
                "reason":"Median of verified months, not a trend." if self.positive else "Missing months are not zero.",
                "observed_months":rows}
class ForecastScreens(unittest.TestCase):
    def test_illustrative(self):
        helper=invoice_test.InvoiceScreenTest();api=ForecastFake(True);at=helper.app(api)
        helper.click(at,"Calculate spending scenario")
        assert api.calls[-1]==("forecast",3,"all")
        assert any(x.label=="Illustrative scenario (not a trend)" and x.value=="$1,050.00" for x in at.metric)
        assert any("Known open commitments: $400.00" in x.value for x in at.text)
    def test_insufficient(self):
        helper=invoice_test.InvoiceScreenTest();api=ForecastFake(False);at=helper.app(api)
        helper.click(at,"Calculate spending scenario")
        assert any("No forecast amount" in x.value for x in at.warning)
        assert not any("Illustrative scenario" in x.label for x in at.metric)
if __name__=="__main__":unittest.main()
