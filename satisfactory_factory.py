#!/usr/bin/env python3
"""Factory metrics from the newest Satisfactory save.

Meant to be run every few minutes. It finds the newest save and, unless it
has already read that one, parses it with GreyHak/sat_sav_parse and writes a
file of Prometheus metrics: buildings, power, machines by state, production
rates, stored items and transport. node_exporter's or Grafana Alloy's
textfile collector can pick that file up.

Reading a save never changes it. If a save can't be parsed (a game update
changed the format), only satisfactory_factory_parse_ok 0 and the save's time
are written, so the panels go blank rather than show old numbers.

Rates are estimates: a machine's recipe rate x clock speed x production boost,
times the share of the last few minutes it spent producing.

Standard library only, plus the parser.
"""

import argparse
import collections
import contextlib
import heapq
import io
import json
import math
import os
import struct
import sys
import time

# A save still being written has a fresh mtime; leave it for the next run.
SETTLE_SECONDS = 20
PURITY = {"IMPURE": 0.5, "NORMAL": 1.0, "PURE": 2.0}
# Below this share of time producing a machine counts as stopped.
RUNNING_SHARE = 0.05
# Splines by class prefix, for the length of what's been laid.
TRACKS = (("Build_RailroadTrack", "Railway"), ("Build_VehiclePath_", "Vehicle paths"),
          ("Build_ConveyorBelt", "Conveyor belts"), ("Build_PipeHyper", "Hypertubes"),
          ("Build_Pipeline", "Pipelines"))
# Vehicles whose distance can't be worked out; only counted.
OTHER_VEHICLES = {"BP_Locomotive_C": "Locomotive", "BP_FreightWagon_C": "Freight car",
                  "BP_DroneTransport_C": "Drone"}


def newest_save(saves_dir):
    """The most recently written .sav as (path, mtime), or None."""
    best = None
    for root, _, files in os.walk(saves_dir):
        for name in files:
            if not name.endswith(".sav") or name.startswith("ServerSettings"):
                continue
            path = os.path.join(root, name)
            try:
                mtime = os.stat(path).st_mtime
            except FileNotFoundError:  # rotated away meanwhile
                continue
            if best is None or mtime > best[1]:
                best = (path, mtime)
    return best


def last_part(path):
    """'/Game/.../Desc_Coal.Desc_Coal_C' -> 'Desc_Coal_C'"""
    return path.rsplit(".", 1)[-1] if path else ""


def standing(pieces):
    """How many of a structural piece's entries are really there.

    A dismantled piece keeps its entry until the server restarts, but loses
    everything it refers to (recipe, colour).
    """
    return sum(any(getattr(field, "pathName", "") for field in piece) for piece in pieces)


class Save:
    """A parsed save as {instance name: (class name, properties)}."""

    def __init__(self, objects, lightweight=(), timestamp=0.0, session="", play_seconds=0):
        self.objects = objects
        self.lightweight = lightweight  # [(type path, count)]
        self.timestamp = timestamp
        self.session = session
        self.play_seconds = play_seconds

    @classmethod
    def read(cls, path, parser):
        with contextlib.redirect_stdout(io.StringIO()):  # its progress bar
            parsed = parser.readFullSaveFile(path)
        classes, objects, lightweight = {}, {}, []
        for level in parsed.levels:
            for h in level.actorAndComponentObjectHeaders:
                classes[h.instanceName] = last_part(getattr(h, "typePath", None) or getattr(h, "className", ""))
            for o in level.objects:
                c = classes.get(o.instanceName, "")
                props = {}
                for name, value in o.properties:
                    props.setdefault(name, value)
                objects[o.instanceName] = (c, props)
                if c == "FGLightweightBuildableSubsystem":
                    lightweight += [(e[0], standing(e[1])) for e in o.actorSpecificInfo[1:]]
        info = parsed.saveFileInfo
        ticks = info.saveDateTimeInTicks  # 100 ns since 0001-01-01, UTC
        return cls(objects, lightweight, ticks / 1e7 - 62135596800, info.sessionName, info.playDurationInSeconds)

    def props(self, ref):
        """Properties of the object a reference points at, or {}."""
        path = getattr(ref, "pathName", None)
        return self.objects.get(path, ("", {}))[1] if path else {}


def fields(struct):
    """A parsed struct ([[name, value], ...], maybe with type info) as a dict."""
    if struct and isinstance(struct[0], (list, tuple)) and struct[0] and isinstance(struct[0][0], (list, tuple)):
        struct = struct[0]
    return {f[0]: f[1] for f in struct}


def stacks(props):
    """An inventory's contents: Counter of item class -> amount."""
    out = collections.Counter()
    for stack in props.get("mInventoryStacks") or []:
        f = fields(stack)
        item, n = f.get("Item"), f.get("NumItems")
        if isinstance(item, (list, tuple)):
            item = item[0]
        path = item if isinstance(item, str) else getattr(item, "pathName", "")
        if n and path:
            out[last_part(path)] += n
    return out


def share_producing(p):
    """Share of the last measured minutes (0-1) the machine was producing."""
    total = (p.get("mLastProductivityMeasurementDuration") or 0) + (p.get("mCurrentProductivityMeasurementDuration") or 0)
    busy = ((p.get("mLastProductivityMeasurementProduceDuration") or 0)
            + (p.get("mCurrentProductivityMeasurementProduceDuration") or 0))
    return min(1.0, busy / total) if total else 0.0


def clock(p):
    return p.get("mCurrentPotential") or p.get("mPendingPotential") or 1.0


def spline_metres(points):
    """Length of a spline: cubic Hermite segments between points, in cm."""
    pts = [fields(p) for p in points or []]
    total = 0.0
    for a, b in zip(pts, pts[1:]):
        p0, m0, p1, m1 = a["Location"], a["LeaveTangent"], b["Location"], b["ArriveTangent"]
        prev = p0
        for step in range(1, 17):
            u = step / 16
            h = (2 * u**3 - 3 * u**2 + 1, u**3 - 2 * u**2 + u, -2 * u**3 + 3 * u**2, u**3 - u**2)
            point = [h[0] * p0[i] + h[1] * m0[i] + h[2] * p1[i] + h[3] * m1[i] for i in range(3)]
            total += math.dist(prev, point)
            prev = point
    return total / 100


def shortest(graph, start, end):
    """Metres along the paths from start to end (Dijkstra), or None."""
    best, queue = {start: 0.0}, [(0.0, start)]
    while queue:
        dist, node = heapq.heappop(queue)
        if node == end:
            return dist
        if dist > best[node]:
            continue
        for nxt, length in graph.get(node, ()):
            if dist + length < best.get(nxt, math.inf):
                best[nxt] = dist + length
                heapq.heappush(queue, (dist + length, nxt))
    return None


def vehicles(save, path_metres):
    """Trucks, tractors and the like, with their route and average speed.

    A vehicle's route is a loop of stations. Every truck station keeps, per
    vehicle, the average time between its visits: one round trip. Speed is
    the loop's length over that time, stops included.
    """
    graph, nodes, visits = collections.defaultdict(list), {}, collections.defaultdict(list)
    for name, (c, p) in save.objects.items():
        if c.startswith("Build_VehiclePath_"):
            ends = [getattr(p.get(k), "pathName", None) for k in ("mStartNode", "mEndNode")]
            graph[ends[0]].append((ends[1], path_metres.get(name, 0.0)))
        elif c.startswith("Build_VehiclePathNode") and len(p.get("mPathNodeGUID") or b"") == 16:
            nodes[struct.unpack("<QQ", bytes(p["mPathNodeGUID"]))] = name
        for visit in p.get("mVehicleTracking") or []:
            f = fields(visit)
            visits[getattr(f.get("OwnerVehicle"), "pathName", None)].append(
                (f.get("AverageTimeBetweenDocks") or 0.0, f.get("TimeSinceLastDocking") or 0.0))
    out = []
    for name, (c, p) in save.objects.items():
        if c != "FGWheeledVehicleIdentifier":
            continue
        ref = getattr(p.get("mOwnerVehicle"), "pathName", None)
        if ref not in save.objects:
            continue
        label = p.get("mVehicleName")
        label = label[3] if isinstance(label, (list, tuple)) and len(label) > 3 else label
        kind = save.objects[ref][0].removeprefix("BP_").removesuffix("_C")
        v = {"id": ref, "type": kind, "state": "parked", "speed_kmh": 0.0, "route_km": None, "trip_seconds": None,
             "name": label if isinstance(label, str) and label else f"{kind} {ref[-4:]}"}
        out.append(v)
        route = [nodes.get(tuple(stop)) for stop in p.get("mVehicleRoute") or []]
        if not p.get("mIsAutopilotEnabled") or len(route) < 2:
            continue
        legs = [shortest(graph, a, b) if a and b else None for a, b in zip(route, route[1:] + route[:1])]
        # A new vehicle, or a station dropped from the route, has no average.
        trips = [(avg, since) for avg, since in visits[ref] if avg > 0]
        if None in legs or not trips:
            v["state"] = "unknown"
            continue
        v["route_km"] = sum(legs) / 1000
        # The stations it visited last; old entries belong to old routes.
        trips = sorted(trips, key=lambda t: t[1])[:len(set(route))]
        v["trip_seconds"] = sum(t[0] for t in trips) / len(trips)
        # No station has seen it for two round trips: stuck or out of fuel.
        if trips[0][1] > 2 * v["trip_seconds"] + 60:
            v["state"] = "stopped"
            continue
        v["state"] = "driving"
        v["speed_kmh"] = v["route_km"] / v["trip_seconds"] * 3600
    return out


def drive(odometer, save, fleet):
    """Adds what each vehicle drove since the last save read.

    odometer: {"session", "play_seconds", "km": {vehicle id: km}}, kept
    between runs. Play time, not clock time: it stands still while the
    server is down.
    """
    same = odometer.get("session") == save.session
    hours = max(0.0, save.play_seconds - odometer["play_seconds"]) / 3600 if same else 0.0
    km = dict(odometer.get("km", {})) if same else {}
    for v in fleet:
        km[v["id"]] = km.get(v["id"], 0.0) + v["speed_kmh"] * hours
    return {"session": save.session, "play_seconds": save.play_seconds, "km": km}


def extract(save, data, purity):
    """{metric: {((label, value), ...): number}} for one save."""
    m = collections.defaultdict(collections.Counter)

    def item(c):
        return data["items"].get(c, {}).get("name", c)

    def building(c):
        if c == "Build_GeneratorIntegratedBiomass_C":  # not in the data
            return "HUB Biomass Burner"
        return data["buildings"].get(c.replace("Build_", "Desc_", 1)) or c.removeprefix("Build_").removesuffix("_C")

    def add(metric, value, **labels):
        m[metric][tuple(labels.items())] += value

    add("unknown_recipes", 0)
    add("power_battery_megawatt_hours", 0)
    for type_path, count in save.lightweight:
        parts = type_path.split("/")
        if count:
            add("structures", count, kind=parts[5] if len(parts) > 5 else "Other")

    path_metres = {}
    for name, (c, p) in save.objects.items():
        kind = next((k for prefix, k in TRACKS if c.startswith(prefix)), None)
        spline = p.get("mSplineData") or p.get("mSplinePoints")
        if kind and spline:
            metres = spline_metres(spline)
            add("track_km", metres / 1000, kind=kind)
            if kind == "Vehicle paths":
                path_metres[name] = metres
        if c in OTHER_VEHICLES:
            add("vehicles", 1, type=OTHER_VEHICLES[c], state="unknown")
    save.fleet = vehicles(save, path_metres)
    for v in save.fleet:
        add("vehicles", 1, type=v["type"], state=v["state"])
        labels = {"vehicle": v["name"], "type": v["type"]}
        add("vehicle_speed_kmh", v["speed_kmh"], **labels)
        if v["route_km"] is not None:
            m["vehicle_route_km"][tuple(labels.items())] = v["route_km"]
            m["vehicle_round_trip_seconds"][tuple(labels.items())] = v["trip_seconds"]

    for name, (c, p) in save.objects.items():
        if c == "FGPowerInfoComponent":
            owner = save.objects.get(name.rsplit(".", 1)[0], ("", {}))[0]
            # Crashed drop pods list a demand but aren't on the grid.
            if owner and "DropPod" not in owner and p.get("mTargetConsumption"):
                add("power_consumption_megawatts", p["mTargetConsumption"], building=building(owner))
            continue
        if c == "FGCentralStorageSubsystem":
            for stored in p.get("mStoredItems") or []:
                f = fields(stored)
                add("stored_items", f.get("Amount") or 0,
                    item=item(last_part(getattr(f.get("ItemClass"), "pathName", ""))), where="depot")
            continue
        if c == "FGResourceSinkSubsystem":
            add("sink_points", sum(p.get("mTotalPoints") or [0]))
            add("sink_coupons", p.get("mNumResourceSinkCoupons") or 0)
            continue
        if not c.startswith("Build_"):
            continue

        add("buildings", 1, building=building(c))
        if c.startswith("Build_StorageContainer") or c.startswith("Build_IndustrialTank"):
            for i, n in stacks(save.props(p.get("mStorageInventory"))).items():
                add("stored_items", n, item=item(i), where="containers")
        if c.startswith("Build_PowerStorage"):
            add("power_battery_megawatt_hours", p.get("mPowerStore") or 0)

        if "Generator" in c or c.startswith("Build_AlienPower"):
            info = save.props(p.get("mPowerInfo"))
            mw = (info.get("mDynamicProductionCapacity") or 0) + (info.get("mBaseProduction") or 0)
            add("power_capacity_megawatts", mw, building=building(c))
            add("generators", 1, building=building(c), state="running" if mw else "off")
            fuel = last_part(getattr(p.get("mCurrentFuelClass"), "pathName", ""))
            energy = data["items"].get(fuel, {}).get("energy")
            burning = info.get("mDynamicProductionCapacity") or 0
            if energy and burning:
                add("consumption_per_minute", burning / energy * 60, item=item(fuel))
                water = data["generators"].get(c.replace("Build_", "Desc_", 1), {}).get("water") or 0
                if water:
                    add("consumption_per_minute", burning * water * 60 / 1000, item=item("Desc_Water_C"))
            continue

        paused = bool(p.get("mIsProductionPaused"))
        share = 0.0 if paused else share_producing(p)
        if "mExtractableResource" in p:
            node = getattr(p["mExtractableResource"], "pathName", "")
            rate = data["miners"].get(c.replace("Build_", "Desc_", 1))
            if rate is None:
                continue
            if c.startswith("Build_WaterPump"):
                resource, pure = "Desc_Water_C", 1.0
            elif node in purity:
                resource, pure = purity[node][0].replace("Well_C", "_C"), PURITY.get(purity[node][1].name, 1.0)
            else:
                add("unknown_nodes", 1)
                continue
            full = rate * pure * clock(p)
            add("production_max_per_minute", full, item=item(resource))
            add("production_per_minute", full * share, item=item(resource))
            continue

        if "mProductivityMonitorEnabled" not in p and "mCurrentRecipe" not in p:
            continue
        if "mInputInventory" not in p or "mOutputInventory" not in p:
            continue  # not a manufacturer
        recipe_name = last_part(getattr(p.get("mCurrentRecipe"), "pathName", ""))
        if not recipe_name:
            add("machines", 1, building=building(c), state="no_recipe")
            continue
        recipe = data["recipes"].get(recipe_name)
        if recipe is None:
            add("unknown_recipes", 1)
            continue
        if paused:
            state = "paused"
        elif share >= RUNNING_SHARE:
            state = "running"
        else:
            out = stacks(save.props(p["mOutputInventory"]))
            state = "backed_up" if any(out[i] >= 2 * n for i, n in recipe["out"]) else "starved"
        add("machines", 1, building=building(c), state=state)
        per_minute = 60 / recipe["time"] * clock(p)
        boost = p.get("mCurrentProductionBoost") or p.get("mPendingProductionBoost") or 1.0
        for i, n in recipe["out"]:
            add("production_max_per_minute", n * per_minute * boost, item=item(i))
            add("production_per_minute", n * per_minute * boost * share, item=item(i))
            add("item_machines", 1, item=item(i), state=state)
        for i, n in recipe["in"]:
            add("consumption_per_minute", n * per_minute * share, item=item(i))
    return m


HELP = {
    "parse_ok": "1 if the newest save was read, 0 if it couldn't be parsed.",
    "parse_seconds": "CPU time spent reading the save.",
    "save_timestamp_seconds": "When the save these numbers come from was made.",
    "play_seconds": "Time played in the save.",
    "info": "The save's session name.",
    "buildings": "Buildings by type, without foundations, walls and other structures.",
    "structures": "Foundations, walls and other structural pieces by kind.",
    "machines": "Production machines by type and state.",
    "item_machines": "Production machines by what they make and state.",
    "generators": "Generators by type and state.",
    "power_capacity_megawatts": "Power the running generators can deliver.",
    "power_consumption_megawatts": "Power drawn at the time of the save.",
    "power_battery_megawatt_hours": "Energy stored in batteries.",
    "production_max_per_minute": "Items per minute if every machine ran all the time.",
    "production_per_minute": "Items per minute over the last minutes before the save (estimate).",
    "consumption_per_minute": "Items per minute used by machines and generators (estimate).",
    "stored_items": "Items in storage containers and in the dimensional depot.",
    "sink_points": "AWESOME Sink points, all time.",
    "sink_coupons": "AWESOME Sink coupons ready to print.",
    "track_km": "Length laid: railway, vehicle paths, belts, pipes, hypertubes.",
    "vehicles": "Vehicles by type and state.",
    "vehicle_speed_kmh": "Average speed over the route, stops included; 0 while stopped.",
    "vehicle_route_km": "Length of one round trip.",
    "vehicle_round_trip_seconds": "Average time for one round trip.",
    "vehicle_distance_km": "Distance driven since recording began (estimate).",
    "unknown_recipes": "Machines whose recipe isn't in factory-data.json.",
    "unknown_nodes": "Miners on a resource node the parser doesn't know.",
}


def esc(v):
    return str(v).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def render(metrics):
    out = []
    for metric in HELP:
        if metric not in metrics:
            continue
        full = f"satisfactory_factory_{metric}"
        out += [f"# HELP {full} {HELP[metric]}", f"# TYPE {full} gauge"]
        for labels, value in sorted(metrics[metric].items()):
            lab = ",".join(f'{k}="{esc(v)}"' for k, v in labels)
            out.append(f"{full}{{{lab}}} {round(value, 3)}" if lab else f"{full} {round(value, 3)}")
    return "\n".join(out) + "\n"


def write_atomic(path, text):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path + ".tmp", 0o644)
    os.replace(path + ".tmp", path)


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


def run(args, now=None):
    """Returns 'none', 'unchanged', 'settling', 'ok' or 'failed'."""
    found = newest_save(args.saves)
    if not found:
        print(f"no saves under {args.saves}", file=sys.stderr)
        return "none"
    path, mtime = found
    if (now or time.time()) - mtime < SETTLE_SECONDS:
        return "settling"
    # The script's own mtime too, so an updated script rereads the save.
    key = f"{path} {mtime} {os.stat(__file__).st_mtime}"
    seen = args.out + ".seen"
    if os.path.exists(seen) and os.path.exists(args.out):
        with open(seen, encoding="utf-8") as f:
            if f.read() == key:
                return "unchanged"

    start = time.process_time()
    try:
        sys.path.insert(0, args.parser)
        import sav_parse
        from sav_data.resourcePurity import RESOURCE_PURITY
        with open(args.data, encoding="utf-8") as f:
            data = json.load(f)
        save = Save.read(path, sav_parse)
        metrics = extract(save, data, RESOURCE_PURITY)
        odometer = drive(read_json(args.out + ".odometer"), save, save.fleet)
        for v in save.fleet:
            metrics["vehicle_distance_km"][(("vehicle", v["name"]), ("type", v["type"]))] += odometer["km"][v["id"]]
        metrics["save_timestamp_seconds"][()] = save.timestamp
        metrics["play_seconds"][()] = save.play_seconds
        metrics["info"][(("session", save.session),)] = 1
        metrics["parse_ok"][()] = 1
        result = "ok"
    except Exception as e:  # whatever a changed format trips over
        print(f"can't read {path}: {type(e).__name__}: {e}", file=sys.stderr)
        metrics = {"parse_ok": {(): 0}, "save_timestamp_seconds": {(): mtime}}
        result = "failed"
    metrics["parse_seconds"] = {(): time.process_time() - start}
    if result == "ok":
        write_atomic(args.out + ".odometer", json.dumps(odometer))
    write_atomic(args.out, render(metrics))
    write_atomic(seen, key)
    print(f"{os.path.basename(path)}: {result} in {time.process_time() - start:.1f}s CPU")
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--saves", required=True, help="directory searched for the newest .sav")
    p.add_argument("--parser", required=True, help="directory with GreyHak/sat_sav_parse (see fetch_parser.py)")
    p.add_argument("--data", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "factory-data.json"),
                   help="recipes, item names and machine rates (default: the factory-data.json next to this script)")
    p.add_argument("--out", required=True, help="the .prom file to write")
    # A failed parse is reported by the metric; the unit fails too, so it
    # shows in systemctl. The next save is tried as usual.
    sys.exit(1 if run(p.parse_args()) == "failed" else 0)


if __name__ == "__main__":
    main()
