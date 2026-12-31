# satisfactory-save-metrics

Reads a [Satisfactory](https://www.satisfactorygame.com/) save and turns it
into Prometheus metrics, with a Grafana dashboard: production and
consumption, machines that are starved or backed up, power, stored items,
buildings, track laid, and what your trucks are doing.

No mods needed, and it never writes to your saves. It works with a dedicated
server or a single-player game; it only needs the folder the saves are in.

## Try it

With Docker, from a clone of this repo:

```bash
SAVES=/path/to/your/SaveGames docker compose -f dev/compose.yml up
```

Then open http://localhost:3000. The panels show the newest save in that
folder, and fill in as the game makes new ones. On Windows the saves are in
`%LOCALAPPDATA%\FactoryGame\Saved\SaveGames`.

This setup is for trying things out: Grafana has no login.

## Run it for real

It needs Python 3.12 or later and nothing from PyPI.

```bash
python3 fetch_parser.py        # once, and after PARSER_VERSION changes
python3 satisfactory_factory.py --saves /path/to/saves \
  --parser sat_sav_parse --out /var/lib/node-textfile/satisfactory_factory.prom
```

1. Run the second command every few minutes, from a systemd timer or cron. A
   save it has already read is skipped.
2. Point the textfile collector of
   [node_exporter](https://github.com/prometheus/node_exporter#textfile-collector)
   or Grafana Alloy at the output's directory.
3. Import `dashboards/factory.json` into Grafana. It expects a Prometheus data
   source with the uid `prometheus`.

It keeps two small files next to the output: `.seen`, the last save it read,
and `.odometer`, the distance driven so far. Back up the second if you care
about it.

One save of 4 MB (44,000 objects) took 3.8 s of CPU and 360 MB of memory. On
a machine that also runs the game server, give it a low priority.

The tick rate panel needs `satisfactory_tick_rate`, which isn't in the save.
It stays empty without a separate exporter for the server's API.

## How to read the numbers

- **Production rates are estimates**: recipe rate x clock speed x production
  boost, times the share of the last few minutes the machine was producing.
- **Backed up** means a stopped machine with a full output: nothing is using
  its parts. **Starved** is any other stopped machine (inputs or power).
- **Power use** is a snapshot at the save. Crashed drop pods are left out:
  they list a demand but aren't on the grid.
- **Capacity** includes overclocking, for generators running at the save.
- **Distance driven** is worked out, not recorded by the game. Each truck
  station keeps every vehicle's average round-trip time, and the route's
  length comes from the vehicle paths. Speed is one over the other, stops
  included. The distance adds up speed x play time from the first save read,
  so it starts at 0. A vehicle no station has seen for two round trips counts
  as **stopped**.
- Only vehicles on truck-station routes have a distance. Trains and drones are
  counted; hand-driven trips aren't measured.

## After a game update

A new save format can break the parser. Then `satisfactory_factory_parse_ok`
is 0 and the panels go blank rather than show old numbers. The current parser
reads saves from game version 1.2; older saves need to be loaded and saved
again first. New recipes that aren't in `factory-data.json` (from game 1.0) are
counted in `satisfactory_factory_unknown_recipes` and left out of the rates.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md).

## Credits and licence

GPL-3.0, see [LICENSE](LICENSE).

- Saves are read with [GreyHak/sat_sav_parse](https://github.com/GreyHak/sat_sav_parse)
  (GPL-3.0), downloaded by `fetch_parser.py`.
- `factory-data.json` is trimmed from
  [Sleavely/satisfactory-savegame-prometheus-exporter](https://github.com/Sleavely/satisfactory-savegame-prometheus-exporter)
  (MIT), which has it from
  [greeny/SatisfactoryTools](https://github.com/greeny/SatisfactoryTools)
  (MIT). Their notices are in [licenses/](licenses/).

Sleavely's exporter is a similar project in TypeScript, with its own
dashboard. Have a look at it too.

Not affiliated with Coffee Stain Studios.
