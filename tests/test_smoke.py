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
        self.proc = subprocess.Popen(
            [godot_bin(), "--headless", "--path", str(FIXTURE), "-s", str(BRIDGE)],
            env=full_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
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
