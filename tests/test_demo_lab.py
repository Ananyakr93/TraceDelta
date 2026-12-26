"""Real built-in scenario tests: no mocked timings or services."""
import unittest, threading, time
from tracedelta.demo import DemoLab
from tracedelta.workspace import Comparison,clean_compare,compare_project,collect_traces
class DemoTests(unittest.TestCase):
    def test_scenarios(self):
        lab=DemoLab()
        try:
            for scenario,expected in [("query","regression"),("clean","within tolerance")]:
                setup=lab.prepare(scenario)
                self.assertEqual(lab.prepare(scenario)["id"],setup["id"])
                self.assertEqual(len({setup["config"]["baseline"],setup["config"]["candidate"],setup["fix"],*(v["url"] for v in setup["variants"])}),6)
                cfg=clean_compare(Comparison(**setup["config"],authorized=True),())
                r=compare_project(cfg,time.monotonic()+90,threading.Event(),lambda x:None)
                trace=collect_traces(r,lab.traces(setup["id"]))
                verdict=r["routes"][0]["comparison"]["status"]
                print(scenario,verdict,r["routes"][0]["comparison"]["delta"],trace["matched_traces"])
                self.assertEqual(verdict,expected)
                self.assertEqual(trace["matched_traces"],96)
                self.assertTrue(r["routes"][0]["comparison"]["exact_match"])
            with self.assertRaises(ValueError):lab.get("expired")
            with self.assertRaises(ValueError):lab.prepare("unknown")
        finally:lab.close()
if __name__=="__main__":unittest.main(verbosity=2)
