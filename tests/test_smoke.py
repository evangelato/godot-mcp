"""Smoke tests (end-to-end): launch the bridge against tests/fixture and talk to it
over its TCP protocol, exactly as server.py does.

    python3 -m unittest discover -s tests -v

Needs a Godot 4 binary (GODOT_BIN, `godot` on PATH, or the macOS app);
skipped otherwise. Runs headless, in real time.
"""

import json
import os
import pathlib
import shutil
import socket
import subprocess
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixture"
BRIDGE = ROOT / "godot_mcp" / "bridge_main.gd"


def godot_bin():
    env = os.environ.get("GODOT_BIN")
    if env:
        return env
    found = shutil.which("godot") or shutil.which("godot4")
    if found:
        return found
    mac = "/Applications/Godot.app/Contents/MacOS/Godot"
    return mac if os.path.exists(mac) else None


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@unittest.skipUnless(godot_bin(), "no Godot binary found")
class BridgeTest(unittest.TestCase):
    def launch(self, **env):
        port = free_port()
        full_env = os.environ.copy()
        full_env.update({"GODOT_MCP_PORT": str(port)}, **env)
        self.log = os.path.join(tempfile.mkdtemp(), "godot.log")
        self._logf = open(self.log, "w")
        self.proc = subprocess.Popen(
            [godot_bin(), "--headless", "--path", str(FIXTURE), "-s", str(BRIDGE)],
            env=full_env, stdout=self._logf, stderr=subprocess.STDOUT,
        )
        self.addCleanup(self._stop)
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                self.sock = socket.create_connection(("127.0.0.1", port), timeout=1)
                self.sock.settimeout(30)
                self.request([])  # first reply means the scene is up
                return
            except OSError:
                time.sleep(0.2)
        self.fail("bridge did not come up on port %d" % port)

    def _stop(self):
        if getattr(self, "sock", None):
            self.sock.close()
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()
        self._logf.close()

    def request(self, steps):
        self.sock.sendall((json.dumps(steps) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = self.sock.recv(65536)
            if not chunk:
                raise OSError("bridge closed the connection")
            buf += chunk
        return json.loads(buf)

    def player_x(self):
        return self.request([])["player"]["x"]

    def crate_y(self):
        return self.request([{"do": "eval", "expr": "get_node('Crate').position.y"}])["evals"][0]["value"]

    # ---- step mode ----

    def test_game_runs_in_real_time_by_default(self):
        self.launch()
        x0 = self.player_x()
        time.sleep(0.5)
        self.assertGreater(self.player_x() - x0, 15, "player drifts while idle")

    def test_step_mode_freezes_the_game_between_batches(self):
        self.launch(GODOT_MCP_STEP_MODE="1")
        x0, y0 = self.player_x(), self.crate_y()
        time.sleep(0.5)
        self.assertEqual(self.player_x(), x0, "player frozen between batches")
        self.assertEqual(self.crate_y(), y0, "physics (rigid body) frozen too")
        res = self.request([{"do": "wait", "frames": 30}])
        self.assertTrue(res["step_mode"])
        self.assertAlmostEqual(res["player"]["x"] - x0, 30.0, delta=2.0,
                               msg="a 30-frame batch advances exactly 30 frames (60 px/s)")

    def test_step_mode_can_be_toggled_at_runtime(self):
        self.launch()
        self.request([{"do": "step_mode", "on": True}])
        x0 = self.player_x()
        time.sleep(0.5)
        self.assertEqual(self.player_x(), x0, "frozen after turning step mode on")
        self.request([{"do": "step_mode", "on": False}])
        x1 = self.player_x()
        time.sleep(0.5)
        self.assertGreater(self.player_x() - x1, 15, "running again after turning it off")

    # ---- recorder ----

    def read_recording(self, path):
        with open(path) as f:
            return [json.loads(line) for line in f if line.strip()]

    def test_recording_logs_batches_and_idle_time(self):
        self.launch()
        start = self.request([{"do": "record_start", "name": "smoke", "every": 1}])
        path = start["recording"]["path"]
        batch = self.request([{"do": "input", "actions": ["ui_right"], "frames": 30}])
        time.sleep(0.5)  # idle: nobody is driving, as when a human plays
        info = self.request([{"do": "record_stop"}])["recording"]
        lines = self.read_recording(path)
        samples = [l for l in lines if l["type"] == "sample"]
        self.assertEqual(lines[0]["type"], "start")
        self.assertEqual(lines[-1]["type"], "stop")
        self.assertTrue(any("ui_right" in s["input"] for s in samples), "held action recorded")
        self.assertTrue(any(s["t"] > batch["t"] + 10 for s in samples), "keeps sampling between batches")
        self.assertFalse(info["active"])
        self.assertAlmostEqual(info["held_frames"]["ui_right"], 30, delta=2)
        self.assertGreater(info["seconds"], 0.8)

    def test_recording_captures_raw_key_presses(self):
        self.launch()
        path = self.request([{"do": "record_start", "name": "keys"}])["recording"]["path"]
        self.request([{"do": "input", "keys": ["D"], "frames": 5}])
        self.request([{"do": "record_stop"}])
        keys = [l for l in self.read_recording(path) if l["type"] == "key"]
        self.assertEqual([(k["key"], k["pressed"]) for k in keys], [("D", True), ("D", False)])

    def test_recording_logs_watch_changes_between_batches(self):
        self.launch()
        path = self.request([
            {"do": "watch", "name": "x10", "expr": "int(get_node('Player').position.x / 10)"},
            {"do": "record_start", "name": "watch"},
        ])["recording"]["path"]
        time.sleep(0.6)  # player drifts 36 px: x10 changes a few times with no batch running
        self.request([{"do": "record_stop"}])
        changes = [l for l in self.read_recording(path) if l["type"] == "event" and l["event"] == "x10"]
        self.assertGreaterEqual(len(changes), 3, "watch changes recorded outside batches")

    def test_step_mode_frames_are_not_recorded(self):
        self.launch(GODOT_MCP_STEP_MODE="1")
        path = self.request([{"do": "record_start", "name": "frozen"}])["recording"]["path"]
        time.sleep(0.5)  # frozen: nothing should be sampled
        self.request([{"do": "wait", "frames": 10}])
        info = self.request([{"do": "record_stop"}])["recording"]
        self.assertLessEqual(info["frames"], 12, "only the batch's frames were simulated")

    def test_watches_skip_frames_without_a_scene(self):
        self.launch()
        self.request([
            {"do": "watch", "name": "x", "expr": "get_node('Player').position.x"},
            {"do": "record_start", "name": "sceneless"},
            {"do": "eval", "expr": "get_tree().current_scene.free()"},
            {"do": "wait", "frames": 10},
            {"do": "record_stop"},
        ])
        with open(self.log) as f:
            log = f.read()
        self.assertNotIn("instance is null", log, "no error spam while there is no scene")

    def test_quit_works_in_step_mode(self):
        self.launch(GODOT_MCP_STEP_MODE="1")
        try:
            self.request([{"do": "quit"}])
        except OSError:
            pass
        self.proc.wait(timeout=10)
        self.assertIsNotNone(self.proc.returncode)


if __name__ == "__main__":
    unittest.main()
