#!/usr/bin/env python3
"""Checks that the dashboards query only satisfactory_ metrics.

Usage: python3 check_dashboards.py [file.json ...]   (default: dashboards/)

These dashboards may be shown on public pages, and a shared dashboard runs
whatever queries are saved in it. So a query may use nothing else that a
Prometheus server happens to hold. Queries this can't follow are refused.
"""
import json
import pathlib
import re
import sys

PREFIX = "satisfactory_"
DATASOURCE = {"type": "prometheus", "uid": "prometheus"}
GRAFANA = {"type": "grafana", "uid": "-- Grafana --"}  # built-in annotations
WORDS = {
    # operators and modifiers
    "and", "or", "unless", "bool", "offset", "by", "without", "on", "ignoring", "group_left", "group_right",
    "inf", "nan",
    # aggregations
    "sum", "min", "max", "avg", "count", "topk", "bottomk", "stddev", "quantile", "group",
    # functions
    "abs", "absent", "avg_over_time", "ceil", "changes", "clamp", "clamp_max", "clamp_min", "count_over_time",
    "delta", "deriv", "floor", "idelta", "increase", "irate", "label_join", "label_replace", "last_over_time",
    "max_over_time", "min_over_time", "present_over_time", "quantile_over_time", "rate", "resets", "round",
    "scalar", "sort", "sort_desc", "sum_over_time", "time", "timestamp", "vector",
}
STRING = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'')
GROUPING = re.compile(r"\b(by|without|on|ignoring|group_left|group_right)\s*\(([\w\s,]*)\)")
SELECTOR = re.compile(r"(\w*)\s*\{([^{}]*)\}")


def problems(expr):
    """What's wrong with one PromQL query, as a list of strings."""
    if "`" in expr or "#" in STRING.sub("", expr):
        return ["backquotes and comments aren't supported here"]
    found = []
    text = STRING.sub('""', expr)
    text = re.sub(r"\$__(rate_interval|interval|range)\b|\$\{__(rate_interval|interval|range)\}", "5m", text)
    text = GROUPING.sub(r"\1 ()", text)
    for name, matchers in SELECTOR.findall(text):
        if not name.startswith(PREFIX):
            found.append(f"a selector without a {PREFIX} metric in front: {name}{{...}}")
        if not re.fullmatch(r'\s*(?:[A-Za-z_]\w*\s*(?:=~|!~|!=|=)\s*""\s*,?\s*)*', matchers) or "__name__" in matchers:
            found.append(f"matchers this check can't follow: {{{matchers}}}")
    text = SELECTOR.sub(r"\1", text)
    if re.search(r"[{}$]", text):
        found.append("braces or variables this check can't follow")
    text = re.sub(r"\[[\w:\s]*\]", "", text)
    text = re.sub(r"(?<![\w:.])(\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?:ms|[smhdwy])?)+(?![\w:])", "", text)
    for name in re.findall(r"[A-Za-z_:][\w:]*", text):
        if not name.startswith(PREFIX) and name.lower() not in WORDS:
            found.append(f"{name} isn't a {PREFIX} metric or a known function")
    return found


def check(dashboard):
    """Problems in a whole dashboard, as a list of strings."""
    found = []

    def walk(node, where):
        if isinstance(node, list):
            for n in node:
                walk(n, where)
            return
        if not isinstance(node, dict):
            return
        where = node.get("title") if isinstance(node.get("title"), str) and node.get("title") else where
        if "libraryPanel" in node:
            found.append(f"{where}: library panels live outside the file")
        source = node.get("datasource")
        if source is not None and source not in (DATASOURCE, GRAFANA):
            found.append(f"{where}: datasource must be {json.dumps(DATASOURCE)}, not {json.dumps(source)}")
        for target in node.get("targets") or []:
            if not isinstance(target, dict) or not isinstance(target.get("expr"), str):
                found.append(f"{where}: a query without a PromQL expr")
        for key, value in node.items():
            if key == "expr":
                found.extend(f"{where}: {p}" for p in (problems(value) if isinstance(value, str) else ["expr isn't text"]))
            walk(value, where)

    walk(dashboard, "dashboard")
    # Grafana can't share a dashboard with variables publicly.
    if (dashboard.get("templating") or {}).get("list"):
        found.append("dashboard: template variables aren't allowed")
    return found


def main(files):
    bad = 0
    for f in files:
        for p in check(json.loads(pathlib.Path(f).read_text(encoding="utf-8"))):
            print(f"{f}: {p}")
            bad += 1
    print(f"{len(files)} dashboards checked, {bad} problems")
    return 1 if bad or not files else 0


if __name__ == "__main__":
    here = pathlib.Path(__file__).resolve().parent
    sys.exit(main(sys.argv[1:] or sorted(str(p) for p in (here / "dashboards").glob("*.json"))))
