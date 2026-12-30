"""Tests for satisfactory_factory.py, without a real save."""
import importlib.util
import json
import os
import pathlib
import tempfile
import types
import unittest

FILES = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("satisfactory_factory", FILES / "satisfactory_factory.py")
sf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sf)
DATA = json.loads((FILES / "factory-data.json").read_text())


def ref(path):
    return types.SimpleNamespace(pathName=path)


def inventory(**items):
    return ("FGInventoryComponent", {"mInventoryStacks": [
        [["Item", [ref(f"/Game/X.{c}"), 0]], ["NumItems", n]] for c, n in items.items()]})


def machine(name, recipe, busy, out=0, **extra):
    """A constructor and its inventories."""
    return {
        name: ("Build_ConstructorMk1_C", {
            "mCurrentRecipe": ref(f"/Game/R.{recipe}"), "mInputInventory": ref(name + ".In"),
            "mOutputInventory": ref(name + ".Out"), "mLastProductivityMeasurementDuration": 300.0,
            "mLastProductivityMeasurementProduceDuration": 300.0 * busy, **extra}),
        name + ".In": inventory(), name + ".Out": inventory(Desc_IronRod_C=out),
    }


def extract(objects, lightweight=(), purity=None):
    return sf.extract(sf.Save(objects, lightweight), DATA, purity or {})


def value(m, metric, **labels):
    return m[metric].get(tuple(labels.items()), 0)


class TestExtract(unittest.TestCase):
    def test_rate_uses_clock_boost_and_busy_share(self):
        # Iron rod: 1 ingot -> 1 rod in 4 s, so 15 a minute.
        m = extract(machine("a", "Recipe_IronRod_C", 0.5, mCurrentPotential=2.0, mCurrentProductionBoost=2.0))
        self.assertAlmostEqual(value(m, "production_max_per_minute", item="Iron Rod"), 60)
        self.assertAlmostEqual(value(m, "production_per_minute", item="Iron Rod"), 30)
        self.assertAlmostEqual(value(m, "consumption_per_minute", item="Iron Ingot"), 15)

    def test_machine_states(self):
        m = extract({**machine("run", "Recipe_IronRod_C", 1.0),
                     **machine("full", "Recipe_IronRod_C", 0.0, out=200),
                     **machine("empty", "Recipe_IronRod_C", 0.0),
                     **machine("off", "Recipe_IronRod_C", 1.0, mIsProductionPaused=16)})
        for state in ("running", "backed_up", "starved", "paused"):
            self.assertEqual(value(m, "machines", building="Constructor", state=state), 1, state)
        self.assertAlmostEqual(value(m, "production_per_minute", item="Iron Rod"), 15)

    def test_unknown_recipe_is_counted_not_fatal(self):
        m = extract(machine("a", "Recipe_FromTheFuture_C", 1.0))
        self.assertEqual(value(m, "unknown_recipes"), 1)

    def test_overclocked_generator_and_its_fuel(self):
        m = extract({"g": ("Build_GeneratorCoal_C", {"mPowerInfo": ref("g.power"),
                                                     "mCurrentFuelClass": ref("/Game/C.Desc_Coal_C")}),
                     "g.power": ("FGPowerInfoComponent", {"mDynamicProductionCapacity": 187.5})})
        self.assertAlmostEqual(value(m, "power_capacity_megawatts", building="Coal-Powered Generator"), 187.5)
        self.assertAlmostEqual(value(m, "consumption_per_minute", item="Coal"), 37.5)
        self.assertAlmostEqual(value(m, "consumption_per_minute", item="Water"), 112.5)

    def test_drop_pods_are_not_consumers(self):
        power = ("FGPowerInfoComponent", {"mTargetConsumption": 40.0})
        m = extract({"pod": ("BP_DropPod_C", {}), "pod.power": power,
                     "Level.c": ("Build_ConstructorMk1_C", {}), "Level.c.power": power})
        self.assertEqual(sum(m["power_consumption_megawatts"].values()), 40)

    def test_miner_rate_uses_node_purity(self):
        pure = types.SimpleNamespace(name="PURE")
        miner = ("Build_MinerMk2_C", {"mExtractableResource": ref("node"), "mCurrentPotential": 1.0,
                                      "mLastProductivityMeasurementDuration": 300.0,
                                      "mLastProductivityMeasurementProduceDuration": 300.0})
        m = extract({"m": miner}, purity={"node": ("Desc_OreIron_C", pure)})
        self.assertAlmostEqual(value(m, "production_per_minute", item="Iron Ore"), 240)
        self.assertEqual(value(extract({"m": miner}), "unknown_nodes"), 1)

    def test_stored_items_and_structures(self):
        m = extract({"s": ("Build_StorageContainerMk1_C", {"mStorageInventory": ref("s.inv")}),
                     "s.inv": inventory(Desc_IronRod_C=300),
                     "d": ("FGCentralStorageSubsystem", {"mStoredItems": [
                         [["ItemClass", ref("/Game/X.Desc_IronRod_C")], ["Amount", 800]]]})},
                    lightweight=[("/Game/FactoryGame/Buildable/Building/Wall/A.A_C", 7)])
        self.assertEqual(value(m, "stored_items", item="Iron Rod", where="containers"), 300)
        self.assertEqual(value(m, "stored_items", item="Iron Rod", where="depot"), 800)
        self.assertEqual(value(m, "structures", kind="Wall"), 7)


def straight(metres):
    """A straight spline along x (positions and tangents in cm)."""
    cm = metres * 100
    return [[["Location", [x, 0, 0]], ["ArriveTangent", [cm, 0, 0]], ["LeaveTangent", [cm, 0, 0]]] for x in (0, cm)]


def loop(since=100.0, autopilot=16, trip=360.0):
    """A tractor between two stations, 1 km out and 2 km back."""
    guids = {"A": bytes(range(16)), "B": bytes(range(16, 32))}
    o = {n: ("Build_VehiclePathNode_DockingStation_C", {"mPathNodeGUID": g}) for n, g in guids.items()}
    o["out"] = ("Build_VehiclePath_Universal_C", {"mSplinePoints": straight(1000), "mStartNode": ref("A"), "mEndNode": ref("B")})
    o["back"] = ("Build_VehiclePath_Universal_C", {"mSplinePoints": straight(2000), "mStartNode": ref("B"), "mEndNode": ref("A")})
    o["station"] = ("Build_TruckStation_C", {"mVehicleTracking": [
        [["OwnerVehicle", ref("t")], ["TimeSinceLastDocking", since], ["AverageTimeBetweenDocks", trip]]]})
    o["t"] = ("BP_Tractor_C", {})
    o["id"] = ("FGWheeledVehicleIdentifier", {
        "mOwnerVehicle": ref("t"), "mVehicleName": [18, 255, 1, "Coal.0"], "mIsAutopilotEnabled": autopilot,
        "mVehicleRoute": [list(sf.struct.unpack("<QQ", g)) for g in guids.values()]})
    return o


class TestStanding(unittest.TestCase):
    def test_dismantled_pieces_are_not_counted(self):
        there = [[0, 0, 1, 0], [1, 2, 3], ref("/Game/S.SwatchDesc_Concrete_C"), ref(""), ref("/Game/R.Recipe_Wall_C"), 6]
        gone = [[0, 0, 1, 0], [1, 2, 3], ref(""), ref(""), ref(""), 0]
        self.assertEqual(sf.standing([there, gone, there]), 2)


class TestTransport(unittest.TestCase):
    def test_track_length(self):
        m = extract({"r": ("Build_RailroadTrack_C", {"mSplineData": straight(500)}),
                     "p": ("Build_Pipeline_C", {"mSplineData": straight(30)}),
                     "h": ("Build_PipeHyper_C", {"mSplineData": straight(70)})})
        self.assertAlmostEqual(value(m, "track_km", kind="Railway"), 0.5)
        self.assertAlmostEqual(value(m, "track_km", kind="Pipelines"), 0.03)
        self.assertAlmostEqual(value(m, "track_km", kind="Hypertubes"), 0.07)

    def test_curved_track_is_longer_than_the_straight_line(self):
        pts = straight(100)
        pts[0][2][1], pts[1][1][1] = [0, 20000, 0], [0, -20000, 0]
        self.assertGreater(sf.spline_metres(pts), 105)

    def test_speed_from_route_and_round_trip(self):
        m = extract(loop())
        labels = {"vehicle": "Coal.0", "type": "Tractor"}
        self.assertAlmostEqual(value(m, "vehicle_route_km", **labels), 3)
        self.assertAlmostEqual(value(m, "vehicle_speed_kmh", **labels), 30)
        self.assertEqual(value(m, "vehicles", type="Tractor", state="driving"), 1)

    def test_stopped_parked_and_unknown(self):
        for state, o in {"stopped": loop(since=5000.0), "parked": loop(autopilot=0), "unknown": loop(trip=0.0)}.items():
            m = extract(o)
            self.assertEqual(value(m, "vehicles", type="Tractor", state=state), 1, state)
            self.assertEqual(value(m, "vehicle_speed_kmh", vehicle="Coal.0", type="Tractor"), 0)

    def test_no_way_back_is_unknown(self):
        o = loop()
        del o["back"]
        self.assertEqual(value(extract(o), "vehicles", type="Tractor", state="unknown"), 1)

    def test_odometer_follows_play_time(self):
        fleet = [{"id": "t", "speed_kmh": 30.0}]

        def at(odometer, play, session="s"):
            return sf.drive(odometer, sf.Save({}, session=session, play_seconds=play), fleet)

        o = at({}, 1000)
        self.assertEqual(o["km"]["t"], 0)
        o = at(o, 1000 + 7200)
        self.assertAlmostEqual(o["km"]["t"], 60)
        self.assertAlmostEqual(at(o, 5000)["km"]["t"], 60)       # an older save was loaded
        self.assertEqual(at(o, 99999, session="new")["km"]["t"], 0)


class TestRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = self.tmp.name
        os.mkdir(d + "/saves")
        self.args = types.SimpleNamespace(saves=d + "/saves", parser=d, data=str(FILES / "factory-data.json"),
                                          out=d + "/out.prom")

    def save(self, name, mtime):
        path = os.path.join(self.args.saves, name)
        with open(path, "wb") as f:
            f.write(b"not a save")
        os.utime(path, (mtime, mtime))
        return path

    def test_newest_save_skips_server_settings(self):
        self.save("a.sav", 100)
        b = self.save("b.sav", 200)
        self.save("ServerSettings.7777.sav", 300)
        self.save("notes.txt", 400)
        self.assertEqual(sf.newest_save(self.args.saves), (b, 200))

    def test_no_saves(self):
        self.assertEqual(sf.run(self.args), "none")
        self.assertFalse(os.path.exists(self.args.out))

    def test_fresh_save_is_left_to_settle(self):
        self.save("a.sav", 1000)
        self.assertEqual(sf.run(self.args, now=1005), "settling")

    def test_unreadable_save_reports_failure_once_and_drops_old_numbers(self):
        with open(self.args.out, "w") as f:
            f.write("satisfactory_factory_buildings 5\n")
        self.save("a.sav", 1000)
        self.assertEqual(sf.run(self.args), "failed")
        with open(self.args.out) as f:
            text = f.read()
        self.assertIn("satisfactory_factory_parse_ok 0", text)
        self.assertNotIn("satisfactory_factory_buildings", text)
        self.assertEqual(sf.run(self.args), "unchanged")

    def test_render_escapes_labels(self):
        self.assertIn('{session="a\\"b"} 1', sf.render({"info": {(("session", 'a"b'),): 1}}))


if __name__ == "__main__":
    unittest.main()
