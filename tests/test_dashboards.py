"""The dashboards, and the check that keeps other metrics out of them."""
import json
import pathlib
import re
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import check_dashboards as cd  # noqa: E402
import satisfactory_factory as sf  # noqa: E402

FILES = sorted((ROOT / "dashboards").glob("*.json"))
# From a separate exporter for the server API.
ELSEWHERE = {"satisfactory_tick_rate"}


class TestDashboards(unittest.TestCase):
    def test_only_our_metrics(self):
        self.assertTrue(FILES)
        for f in FILES:
            self.assertEqual(cd.check(json.loads(f.read_text())), [], f.name)

    def test_metrics_exist(self):
        known = {f"satisfactory_factory_{m}" for m in sf.HELP} | ELSEWHERE
        for f in FILES:
            for expr in re.findall(r'"expr": ("(?:[^"\\]|\\.)*")', f.read_text()):
                self.assertLessEqual(set(re.findall(r"satisfactory_\w+", json.loads(expr))), known, f.name)


class TestCheck(unittest.TestCase):
    def test_accepts(self):
        for expr in ('sum by (item) (satisfactory_factory_stored_items{where="depot"}) > 0',
                     "topk(10, rate(satisfactory_factory_sink_points[$__rate_interval]) * 60)",
                     "avg_over_time(satisfactory_tick_rate[15m:1m] offset 1d) / 1e3"):
            self.assertEqual(cd.problems(expr), [], expr)

    def test_refuses(self):
        for expr in ("up", "node_uname_info", 'satisfactory_tick_rate or up{job="x"}', '{__name__=~".+"}',
                     '{job="x"}', 'satisfactory_x{__name__="up"}', '{"up"}', 'satisfactory_x or {"up"}',
                     "sum by (item) (up)", "satisfactory_x # \n or up", "satisfactory_x or `up`", "$metric",
                     "count(count by (instance) (up))", "job:up:sum", "satisfactory_x or on (up) up",
                     'satisfactory_x * on (instance) group_left (nodename) node_uname_info'):
            self.assertTrue(cd.problems(expr), expr)

    def test_refuses_other_sources(self):
        panel = {"title": "x", "targets": [{"expr": "satisfactory_x", "datasource": {"type": "loki", "uid": "loki"}}]}
        self.assertTrue(cd.check({"panels": [panel]}))
        self.assertTrue(cd.check({"panels": [{"targets": [{"rawSql": "select 1"}]}]}))
        self.assertTrue(cd.check({"templating": {"list": [{"name": "v"}]}}))


if __name__ == "__main__":
    unittest.main()
