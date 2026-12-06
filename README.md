# Visual Memory Engine — ESP32-CAM prototype

A camera that remembers where things were.

```
ESP32-CAM --Wi-Fi--> FastAPI server --> vision model --> memory (SQLite) --> dashboard
                          |                                   ^
                          +-- snapshot saved as evidence ------+
```

Ask it *"Where was Dad's watch last seen?"* and it answers with a place, a
time, a confidence, and the photo it based that on.

This is Phase 1 of [the project brief](visual_memory_engine_project_brief.md):
the single-camera last-seen loop.

**It can:** register objects, places, people and cameras; accept frames from a
camera; ask a vision model what it sees; store structured observations with
evidence; answer last-seen and timeline questions; collapse repeated sightings
into location spans.

**It deliberately cannot (yet):** recognise a *specific* watch versus any
watch, track people across cameras, detect falls, or infer intent. Perception
is only as good as the model behind it — the memory layer is built so that
model can be replaced without touching anything else.

---

## 1. Run it in five minutes — no camera, no API key

Everything below runs **from the repository root**, not from `laptop/`.

### Install

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r laptop/requirements.txt
```

On macOS/Linux the activate line is `source .venv/bin/activate`.

### Configure

```bat
copy laptop\.env.example laptop\.env
```

The defaults use `VLM_PROVIDER=mock` — a stand-in that invents plausible
observations from your registry so you can see the whole system work before
paying for a single model call.

### Prove the memory loop

```bat
python -m laptop.seed_demo
```

This plays the brief's first exercise into memory and queries it back:

```
Timeline
  Tue 08:00  coffee table       flat, face up, near the remote
  Tue 08:05  with Dad           on his left wrist
  Tue 08:10  kitchen counter    beside the kettle

Q: Where was Dad's watch last seen?
A: kitchen counter at Tue 08:10 (confidence 88%)
```

It seeds the most recent morning that has actually happened, so the demo never
contains a sighting from the future. Re-running replays the same morning
rather than stacking duplicates.

### Start the server

```bat
python -m uvicorn laptop.app:app --host 0.0.0.0 --port 8000
```

Or double-click `laptop\start_windows.bat`.

Open **http://127.0.0.1:8000**.

### Send it a frame

In a second terminal (with the venv activated):

```bat
python -m laptop.fake_camera --count 3 --interval 2
```

Watch the dashboard: the live panel updates, observations appear under
**Recent activity**, and **Ask memory** now answers from real frames.

You can also replay your own photos through the pipeline:

```bat
python -m laptop.fake_camera photo1.jpg photo2.jpg
```

---

## 2. Connect a real vision model

Edit `laptop/.env` and restart the server. Pick one provider.

### OpenRouter (easiest hosted option)

```ini
VLM_PROVIDER=openrouter
OPENROUTER_API_KEY=sk-or-...
VLM_MODEL=qwen/qwen2.5-vl-72b-instruct
```

### OpenAI, or any OpenAI-compatible endpoint

```ini
VLM_PROVIDER=openai
OPENAI_API_KEY=sk-...
VLM_MODEL=gpt-4o-mini
# OPENAI_BASE_URL=https://api.openai.com/v1
```

### Ollama (local, no API cost, needs a decent GPU)

```ini
VLM_PROVIDER=ollama
VLM_MODEL=qwen2.5vl:7b
OLLAMA_BASE_URL=http://127.0.0.1:11434
```

Pull the model first with `ollama pull qwen2.5vl:7b`.

Check what the server thinks it is using:

```bat
curl http://127.0.0.1:8000/health
```

### Register what you want remembered — this matters

The prompt is **generated from your registry**. The model is given your exact
object, place and people names and told not to invent others; anything it
names outside that list is discarded. An empty registry means every frame is
stored as evidence and produces zero observations.

Use the **Registry** section at the bottom of the dashboard to add:

| Add | Example | Notes |
|---|---|---|
| Object | `Dad's watch`, owner `Dad`, aliases `watch, wristwatch` | Aliases let you (and the model) use loose names |
| Place | `kitchen` (room), `kitchen counter` (landmark) | Landmarks are the useful ones for last-seen |
| Person | `Dad` | An object "with Dad" is a valid location |
| Camera | `esp32cam-1`, watching `living room` | Match the name in the firmware |

---

## 3. Flash the ESP32-CAM

Targets the common AI Thinker ESP32-CAM board.

1. Copy the secrets template:

   ```bat
   copy esp32cam\esp32cam_vlm\secrets.h.example esp32cam\esp32cam_vlm\secrets.h
   ```

2. Fill in `WIFI_SSID`, `WIFI_PASSWORD`, and `SERVER_IP` — your laptop's IPv4
   address on the same Wi-Fi network. Find it with:

   ```bat
   ipconfig
   ```

   Look for something like `192.168.1.20`. `secrets.h` is gitignored.

3. In `esp32cam_vlm.ino`, check the two settings at the top:
   `CAMERA_NAME` (must match the camera you registered) and
   `CAPTURE_INTERVAL_SECONDS` (10 by default — each frame is a model call).

4. Upload with the Arduino IDE or PlatformIO, then press the reset button.

5. Open the serial monitor at 115200 baud. Each frame prints the server's
   reply:

   ```
   POST response: 200, image bytes: 24518
   {"ok":true,"evidence":"20260902_081007_412.jpg","observations":1,...}
   ```

The firmware posts JPEGs to `http://SERVER_IP:8000/camera/frame?camera=esp32cam-1`.

**Windows Firewall will block this the first time.** Allow Python on private
networks, or the ESP32 will report connection errors while the server looks
perfectly healthy on localhost.

---

## 4. How it is put together

| File | Role |
|---|---|
| [`laptop/memory.py`](laptop/memory.py) | The memory service. Schema, registry, observations, queries. Never calls a model. |
| [`laptop/perception.py`](laptop/perception.py) | Vision models. Builds the prompt, parses the JSON, degrades gracefully. Knows nothing about storage. |
| [`laptop/app.py`](laptop/app.py) | HTTP layer: camera ingest, memory API, dashboard. |
| [`laptop/static/index.html`](laptop/static/index.html) | The dashboard. |
| [`laptop/seed_demo.py`](laptop/seed_demo.py) | The brief's first exercise, as runnable proof. |
| [`laptop/fake_camera.py`](laptop/fake_camera.py) | Post frames without hardware. |
| [`laptop/tests/`](laptop/tests) | 38 tests covering memory, the API, the demo seed, and model-output parsing. |

The separation is the point: ingestion is a *client* of the memory service,
exactly like the dashboard is. Swapping the vision model — or replacing it
with a detector plus embeddings — must not require touching `memory.py`.

### What gets stored

```
people ─┐
places ─┼─> observations ──> evidence (the snapshot on disk)
objects ┘        │
cameras ─────────┘

perceptions   raw model output, kept separately from what we believe
aliases       alternative names for objects, places and people
```

Three rules the schema enforces:

- **History is append-only.** Nothing is ever updated in place. "Where is it
  now" is derived from the newest observation, not stored as state.
- **Every observation can be traced back** to the snapshot and the raw model
  text that produced it.
- **Unregistered things are not invented.** An unknown object is refused; an
  unknown place is preserved as free text in `detail` rather than becoming a
  fake place.

Data lives in `laptop/data/memory.db` (SQLite) and `laptop/captures/` — both
gitignored. Delete them to start clean.

---

## 5. API

Memory (the part that matters):

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/observations` | Record one observation |
| `GET` | `/objects/{id}/last-seen` | Answer + time + confidence + evidence |
| `GET` | `/objects/{id}/timeline` | Observations plus compressed location spans |
| `GET` | `/places/{id}/objects` | What is currently in a place |
| `GET` | `/query/last-seen?object=watch` | Same as last-seen, by name or alias |

Registry: `GET`/`POST` on `/objects`, `/places`, `/people`, `/cameras`.

Ingest and status: `POST /camera/frame`, `GET /api/status`, `GET /health`,
`GET /captures/{filename}`.

Interactive docs while the server runs: **http://127.0.0.1:8000/docs**

Recording an observation by hand:

```bat
curl -X POST http://127.0.0.1:8000/observations -H "Content-Type: application/json" -d "{\"object\":\"watch\",\"place\":\"kitchen counter\",\"confidence\":0.9}"
```

---

## 6. Tests

```bat
python -m pytest laptop/tests -q
```

They use a temporary database and the mock provider, so they need no API key
and never touch your real data.

---

## 7. Troubleshooting

| Symptom | Cause |
|---|---|
| Dashboard says *0 observations* after frames arrive | Nothing registered. Add an object in the Registry panel. |
| Live panel shows a red error line | The model call failed — the text names the setting to fix. The frame is still stored. |
| ESP32 prints `POST response: -1` | Wrong `SERVER_IP`, different Wi-Fi network, or Windows Firewall blocking Python. |
| ESP32 prints `POST response: -11` | Timeout: the model took too long. Raise `CAPTURE_INTERVAL_SECONDS`, or use a faster model. |
| `ModuleNotFoundError: No module named 'laptop'` | You are inside `laptop/`. Run from the repository root. |
| Model returns prose instead of JSON | Some small models cannot follow the format. The text is kept as a summary; try a stronger vision model. |
| Snapshot link 404s | `CAPTURE_RETENTION` deleted the file. Set it to `0` to keep everything. |

---

## 8. Security

Keep this on your local Wi-Fi. There is no authentication, and the API will
happily serve every snapshot to anyone who can reach port 8000 — **do not
forward that port to the internet.** Hosted providers see every frame you
send them; `ollama` and `mock` keep images on your machine.

Both secret files (`laptop/.env`, `esp32cam/esp32cam_vlm/secrets.h`) are
gitignored. Keep it that way.

---

## 9. What comes next

Phase 2 in the brief is *reliable memory*: promote the read-time spans into
stored events, add the human clarification queue for low-confidence
observations, and start measuring accuracy against a labelled set of frames
rather than by eye.
