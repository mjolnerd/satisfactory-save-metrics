# Contributing

Issues and pull requests are welcome: new panels, metrics, fixes, or a report
that a number looks wrong compared with the game.

## Trying a change

```bash
SAVES=/path/to/your/SaveGames docker compose -f dev/compose.yml up
```

- **Reader:** edit `satisfactory_factory.py`. A save is read again within 10
  seconds of the script changing. The metrics are in Prometheus at
  http://localhost:9090.
- **Dashboard:** edit it at http://localhost:3000, then export it as JSON and
  replace `dashboards/factory.json`. Grafana can't save to the file itself.
  Keep the `uid`, and leave "Export for sharing externally" off.

## Tests

```bash
python3 fetch_parser.py
python3 -m unittest discover -s tests
python3 check_dashboards.py
```

GitHub runs the same on every pull request.

## Rules

- **Don't rename metrics or labels.** It breaks everyone's history and
  panels. Add a new one instead, or open an issue first.
- **Dashboards query only `satisfactory_` metrics,** without template
  variables. Some are shown on public pages, where any other metric would leak
  something about the server. `check_dashboards.py` enforces it. If it refuses
  a harmless query, extend its list of functions.
- **Python's standard library only,** plus the parser.
- **New metrics** need an entry in `HELP` and a test.
- **Keep the number of series small.** A label per item or building type is
  fine; one per machine isn't.

## Updating the parser

Put the new commit of GreyHak/sat_sav_parse in `PARSER_VERSION`, run
`fetch_parser.py` and the tests, and try it on a save from the new game
version.

## Sample saves

Every `.sav` in `tests/saves` is read by the tests. A save names the players
in it, so add only one you made yourself, for this, and are happy to publish.
Small ones, please.
