# godot-mcp

An MCP server that lets Claude (or any MCP client) **play a Godot 4 game**:
send frame-accurate inputs, read back telemetry and events, take screenshots,
query and mutate the scene. Works with any Godot 4 project with **zero files
installed into the game** — the in-game half is injected at launch via Godot's
`-s` script flag.

No Python dependencies: stdlib + your Godot binary.

## Setup (per game project)

Requires [uv](https://docs.astral.sh/uv/) (`brew install uv`, or
`curl -LsSf https://astral.sh/uv/install.sh | sh`). No clone needed: `uvx`
fetches and runs the server straight from GitHub.

Add `.mcp.json` at the game project root:

```json
{
  "mcpServers": {
    "godot": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/evangelato/godot-mcp", "godot-mcp"],
      "env": {
        "GODOT_MCP_NOTES": "Controls: ui_left/ui_right move, ui_accept jumps. ..."
      }
    }
  }
}
```

`GODOT_MCP_NOTES` is optional but recommended: it's appended to the `play_steps`
tool description, so a fresh Claude session knows the game's controls and
useful watch expressions without reading the source.

Approve the server on the next Claude Code session in that project. Done.

To pin a version, append a tag or commit: `git+https://github.com/evangelato/godot-mcp@v1.0.0`.
uv caches the download. To pick up new commits, add `"--refresh"` as the first
arg (re-checks GitHub on every start), or run
`uvx --refresh --from git+https://github.com/evangelato/godot-mcp godot-mcp` once by hand.

**Hacking on godot-mcp itself?** Point the config at your local clone instead:
`"args": ["--from", "/path/to/godot-mcp", "godot-mcp"]`, or run it without uv:
`"command": "python3", "args": ["-m", "godot_mcp"]` with the clone on `PYTHONPATH`.

## Tools

| Tool | What it does |
|---|---|
| `play_steps` | Execute a batch of input steps frame-accurately; returns telemetry samples + events |
| `screenshot` | Returns a PNG of the game view directly in the tool result |
| `get_state` | Player position/velocity/floor + active watch values |
| `get_scene_tree` | Node names/types/positions — orientation before writing expressions |
| `eval` | Evaluate a Godot Expression against the current scene |
| `reset_level` | Reload the scene fresh |
| `start_recording` / `stop_recording` | Continuously log state + inputs to JSONL (e.g. while a human plays); summary on stop |
| `launch_game` / `quit_game` | Lifecycle (all tools auto-launch on demand) |

Game-specific telemetry comes from **watch expressions** rather than code:

```json
[{"do": "watch", "name": "hp", "expr": "get_node('Player').hp"},
 {"do": "input", "actions": ["ui_right"], "frames": 60}]
```

emits an event every time the value changes and includes it in every sample.
The full step language is documented in the `play_steps` tool description and
at the top of `bridge_main.gd`.

## Tests

`tests/test_smoke.py` launches the bridge headless against a tiny fixture
project (`tests/fixture/`) and drives it over the TCP protocol:

```
python3 -m unittest discover -s tests -v
```

Needs a Godot 4 binary (same lookup as the server); skipped otherwise.

## How it works

```
Claude ⇄ (MCP stdio) ⇄ server.py ⇄ (TCP 127.0.0.1:7777) ⇄ bridge_main.gd ⇄ game
```

`godot_mcp/server.py` launches `godot --path <project> -s bridge_main.gd`. That script
boots a custom SceneTree: it instantiates the project's autoloads and main
scene, then runs a bridge node that executes step batches in
`_physics_process` and replies with newline-delimited JSON.

## Configuration (env vars, set in `.mcp.json`)

| Var | Default | Purpose |
|---|---|---|
| `GODOT_MCP_PROJECT` | cwd | Game project dir (or pass as argv[1]) |
| `GODOT_BIN` | `godot` on PATH, else /Applications/Godot.app | Godot 4 binary |
| `GODOT_MCP_PORT` | 7777 | Bridge TCP port — set per project to run several games at once |
| `GODOT_MCP_SCENE` | project main scene | Scene to load |
| `GODOT_MCP_PLAYER` | first CharacterBody2D/3D | "Player" node for telemetry/camera/teleport |
| `GODOT_MCP_NOTES` | — | Game-specific docs appended to `play_steps` |
| `GODOT_MCP_STEP_MODE` | off | `1` = launch in step mode (frozen between batches) |

## Notes & caveats

- The game runs **windowed by default** (screenshots need a render target),
  so you can watch Claude play. `launch_game` with `headless: true` runs
  without a window — telemetry/eval/watches work, screenshots don't — and
  adding `fast_sim: true` decouples the simulation from real time (~4x+
  speedup; scales with scene weight). Use headless+fast_sim for big
  regression batteries, soaks, and CI; use windowed for discovery and
  anything visual. `GODOT_MCP_HEADLESS=1` makes headless the default;
  `GODOT_MCP_EXTRA_ARGS` passes arbitrary extra Godot flags.
- **Step mode** (`launch_game` with `step_mode: true`, or a
  `{"do":"step_mode","on":true}` step): the game only advances while a batch
  runs and is paused in between, so an agent can spread one continuous
  sequence (a swing, a chase) over many tool calls without the world drifting
  while it thinks. It uses `SceneTree.paused`, which also stops physics; the
  bridge keeps serving. A pause the game set itself is left alone.
- **Recording a human playtest**: launch windowed with step mode off, add
  any `watch` steps you care about, call `start_recording`, and let the
  person play in the game window. Every frame (or every N) is logged with
  the held input actions, plus each raw key/gamepad press, to
  `<tmp>/godot_mcp/<project>/recordings/<name>.jsonl`, flushed as it goes so
  it can be read live. `stop_recording` returns per-scene time and
  per-action hold times. Paused (step-mode) frames aren't logged.
- In 2D, a follow-camera is attached to the player unless the game already has
  a current camera. Screenshots are the previous rendered frame (~16 ms stale).
- The server verifies the project identity of whatever is on the port, so two
  projects can't cross-talk; they just need distinct `GODOT_MCP_PORT`s to run
  simultaneously.
- Autoloads are re-created manually (script mode skips them); plain scripts and
  scene autoloads are supported.
- Raw-key input (`"keys": ["Z"]`) covers games that read
  `Input.is_key_pressed()` directly; input-map actions cover everything else.
  Frames are physics frames (60/s by default).
- Dev tool: the bridge listens on localhost only and can mutate game state by
  design. Don't ship it in a release build.
