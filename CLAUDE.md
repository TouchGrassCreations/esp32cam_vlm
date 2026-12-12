# Notes for Claude

A prototype on the way to the **Visual Memory Engine**: an evidence-first camera system that answers caregiver questions like "where was Dad's watch last seen?". Today it is ESP32-CAM -> Wi-Fi -> FastAPI on the laptop -> VLM (OpenAI-compatible API or Ollama) -> browser dashboard.

## Read first

- `visual_memory_engine_project_brief.md` - the product brief and design philosophy (evidence first, no false certainty, memory rather than surveillance).
- `docs/tech-stack-options.md` - five candidate stacks for the MVP and the observation/event contract they all share.

## Running it

```bash
pip install -r laptop/requirements.txt
uvicorn laptop.app:app --host 0.0.0.0 --port 8000   # or laptop/start_windows.bat
```

- Laptop config in `.env`; firmware Wi-Fi config in `esp32cam/esp32cam_vlm/secrets.h` (from `secrets.h.example`). Both are gitignored: never commit credentials.
- Keep port 8000 on the local network. Don't suggest exposing it to the internet.

## Rules

- The ESP32-CAM is not the product: keep perception replaceable behind the observation/event contract.
- Observations are append-only; only events derived from cited observations may assert a fact.

## Status

Open work is tracked in `C:\Users\ACER\OneDrive\Documents\Project Hub\TASKS.md` (tag `[esp32cam_vlm]`).
