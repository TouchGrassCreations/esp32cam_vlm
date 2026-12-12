# Five Stacks for the Memory Engine

Reviewed: August 2026.
Today: ESP32-CAM -> FastAPI -> hosted VLM -> HTML page.
MVP target: "Where was Dad's watch last seen?"

The brief is clear that the ESP32-CAM is not the product and that perception must
stay replaceable. So the real choice is not which camera or which model. It is
**how much of the perception pipeline you own, and where the evidence lives.**

---

## 0. What does not change between them

All five stacks write the same records. If this contract holds, swapping
perception is a worker rewrite, not a migration.

An `observation` is raw and append-only: something a camera saw, at a time, with
a confidence and a pointer to the pixels that justify it. It is never edited.
An `event` is a compressed state change derived from observations, and it cites
the observations it came from. Nothing else may assert a fact.

```
observation
  id              uuid
  camera_id       fk
  captured_at     timestamptz
  object_id       fk            -- nullable while unresolved
  place_id        fk
  person_id       fk            -- nullable
  state           enum          -- held | on_surface | visible
  confidence      float
  claim_type      enum          -- confirmed | probable | unresolved
  evidence_id     fk            -- the pixels. always.
  producer        text          -- model + version that said it

event
  id              uuid
  object_id       fk
  from_place      fk
  to_place        fk
  occurred_at     timestamptz
  observation_ids uuid[]        -- provenance, not a summary
```

## 0.1 Three questions that actually discriminate

1. **Do you need _instance_ identity on day one?** "A watch" is solved.
   "_Dad's_ watch, not the spare one" needs reference photos and an embedding index.
2. **Can home video leave the house?** For dementia care this is a product
   decision before it is an engineering one, and it is hard to walk back.
3. **Who touches it in 90 days?** You alone, or a caregiver with a login?
   Roles, permissions and the clarification queue can be bought instead of built.

---

## Side by side

| Stack | First demo | Perception runs | Instance ID | Video leaves home | Where it breaks |
|---|---|---|---|---|---|
| 1. Sprint | 3-5 days | Hosted API | No | Yes | 2nd camera; per-frame cost |
| 2. Reference | 4-6 weeks | Your GPU box | Yes | No | You maintain the whole pipeline |
| 3. Piggyback | 1-2 weeks | Frigate | Partial | No | Frigate's class-level object model |
| 4. Edge | 6-10 weeks | Jetson / Pi in the home | Yes | Never | Small-VLM reasoning; per-home BOM |
| 5. Product | 2-3 weeks | Anywhere | Yes | Evidence does | Patient snapshots on rented infra |

---

## Stack 1 - Sprint: Python monolith, hosted eyes

Everything you already have, plus a real schema. Built to satisfy the five-day
sprint and then be thrown away at the perception layer, not the memory layer.

| Layer | Choice |
|---|---|
| Camera | ESP32-CAM, HTTP POST (unchanged) |
| Runtime | FastAPI + Uvicorn (unchanged) |
| Perception | Hosted VLM, JSON-schema structured output |
| Memory | SQLite (WAL) + SQLModel |
| Evidence | Content-hashed files on disk |
| UI | Jinja2 + HTMX, no build step |
| Deploy | One process, one laptop |

**What you get.** The brief's Day 3 exercise verbatim: hardcode three
observations of a watch, make `last-seen` answer correctly, then let a real VLM
write those rows instead of you. Structured outputs mean the model returns an
observation record, not prose you have to parse. No Docker, queue, GPU or second
machine.

**What it costs you.**
- No instance identity. The VLM says "a wristwatch on a table." It cannot tell
  you it is *Dad's* watch, which is the entire product.
- Cost scales with frames. Gate on motion at the ESP32 or you pay per image, all
  day, mostly for empty rooms.
- SQLite is a one-writer database. Fine for one camera, a wall the moment
  perception is a separate process.

**First move.** Add `observations` and `events` to `laptop/app.py` before
touching the model call. Answer the watch question from fake rows.

---

## Stack 2 - Reference: the brief's architecture, 2026 parts

Detection, tracking and instance embeddings you run yourself, with Postgres as
the single source of provenance. Highest ceiling, slowest start.

| Layer | Choice |
|---|---|
| Camera | ESP32-CAM now, RTSP later |
| Detect | YOLO26-n/s (NMS-free) |
| Identity | DINOv3 embeddings |
| Open-vocab | SAM 3 (text-prompted) |
| VLM | Swappable: Ollama <-> API |
| Bus | Redis Streams or NATS JetStream |
| Memory | PostgreSQL + pgvector |
| Evidence | MinIO (S3 API) |
| UI | SvelteKit or Next.js |
| Deploy | docker compose, NVIDIA box |

**What you get.**
- Instance identity, properly. DINOv3 is the fine-grained-detail model, matching
  *this* watch against reference photos of *this* watch, where CLIP would only
  tell you "watch." Register an object from a few photos, store vectors in
  pgvector, match at query time.
- YOLO26 (Jan 2026) dropped NMS entirely and is built edge-first, so the weights
  you prototype with export cleanly to the box you eventually ship.
- SAM 3 segments and tracks every instance of a noun phrase across video, the
  natural bridge from a typed "where's the watch" to pixels.
- One database holds events and vectors, so provenance stays transactional.
  pgvector is comfortable well past the scale a handful of homes will produce.

**What it costs you.** You now own a perception pipeline: motion gating,
tracking across frames, occlusion, re-identification after an object leaves
view, model updates. The brief lists these as the major technical challenges.
This stack hands you all of them at once, and none of them are the memory engine
you are trying to prove.

**First move.** Skip the bus and the UI. Prove one thing offline: can DINOv3
embeddings distinguish your watch from a second, similar watch across lighting
and angle? If not, no amount of architecture saves this.

---

## Stack 3 - Piggyback: Frigate does perception, you do memory

Let a mature open-source NVR handle every pixel problem and subscribe to its
event stream. Your differentiator was never motion detection.

| Layer | Choice |
|---|---|
| Camera | RTSP (IP cam, or ESP32-S3/P4) |
| Perception | Frigate NVR |
| Accel | Intel iGPU / OpenVINO |
| Bus | MQTT (Frigate publishes) |
| Memory | FastAPI + Postgres/pgvector |
| Evidence | Frigate snapshots + clips |
| UI | Yours, for caregivers |
| Deploy | docker compose, mini-PC |

**What you get.**
- The unglamorous 70%, free: motion gating before inference, tracked objects
  with stable IDs, snapshot and clip retention, hardware acceleration, and a
  debugging UI you would otherwise build twice.
- Frigate already embeds thumbnails with CLIP for semantic search and can call a
  VLM to write object descriptions, so part of your observation builder is
  config rather than code.
- Face recognition ships in-box, covering the brief's "associated person" field
  without a second identity project.
- Your weeks go to event compression, provenance and the last-seen query.

**What it costs you.**
- Your ESP32-CAM does not fit. Frigate wants RTSP. The prototype camera becomes
  a dev toy and you buy real cameras, which the brief arguably wants anyway.
- Class-level, not instance-level. Frigate says "a person", "a cell phone".
  Distinguishing *Dad's* watch is still your embedding index over its crops.
- You inherit an upstream project's release cadence and object taxonomy. Check
  its licence against your commercial plans before you are deep in.

**First move.** Run Frigate against one cheap RTSP camera and log
`frigate/events` to a file for a day. If that stream can carry your observation
record, this stack just saved you a month.

---

## Stack 4 - Edge: nothing leaves the house

All inference on a box in the home; only structured events sync out. For
dementia care this is a positioning decision as much as an architecture.

| Layer | Choice |
|---|---|
| Compute | Jetson Orin Nano Super (~67 TOPS) |
| Budget alt | Raspberry Pi 5 + Hailo-8L (13 TOPS) |
| Camera | ESP32-P4 (H.264 in hardware) |
| Detect | YOLO26 -> TensorRT / HEF |
| Identity | DINOv3-S |
| VLM | Qwen-VL 3B / SmolVLM / Moondream |
| Serving | vLLM (Jetson) or llama.cpp (Pi) |
| Memory | Postgres + pgvector on-box |
| Sync | Events only, encrypted |

**What you get.**
- A sentence you can say to a family: no footage of your father ever leaves this
  house. Durable differentiation against every cloud camera, and it closes the
  brief's privacy section by construction.
- No per-frame bill, so you can afford to look at every frame instead of
  rationing inference, which is what continuous memory actually needs.
- Jetson Orin Nano Super sits around 67 TOPS and was repriced to roughly $399 in
  July 2026. A Pi 5 with a Hailo-8L is cheaper and lower power if you can live
  inside a small detection model.
- ESP32-P4 encodes H.264 in hardware rather than the ESP32-CAM's bandwidth-hungry
  MJPEG, but **it has no built-in radio** - pair it with an S3 or C6 for Wi-Fi.

**What it costs you.**
- A 2-3B local VLM reasons noticeably worse than a frontier API. Scene
  descriptions get thinner exactly when you are trying to prove the concept.
- Per-home hardware cost, physical installs, remote debugging of a box you
  cannot SSH into casually.
- Slow iteration: every model change is an export-and-flash cycle.

**First move.** Do not buy hardware yet. Run Qwen2.5-VL 3B under Ollama on your
laptop against 50 real ESP32-CAM captures and compare its observations to the
hosted model's. If the small model cannot fill the observation record, you know
for a few hours' work rather than $400.

---

## Stack 5 - Product: managed backend, real caregivers

Buy auth, roles, evidence storage and realtime; build only perception and
memory. Fastest route to someone other than you using it.

| Layer | Choice |
|---|---|
| Backend | Supabase (Postgres) |
| Roles | Row Level Security |
| Vectors | pgvector, same DB |
| Evidence | Storage + signed URLs |
| Live | Realtime (WAL subscriptions) |
| Perception | Python worker, GPU host or home |
| UI | Next.js PWA |
| Escape hatch | Self-host the whole thing |

**What you get.**
- The brief's authorization table becomes RLS policies. Primary caregiver,
  approved collaborator, viewer, person receiving care: a weekend of row
  policies instead of a bespoke permissions layer.
- Evidence gets expiring signed URLs for free, which is the correct way to show
  a caregiver a snapshot of their father and a genuinely annoying thing to build.
- Realtime subscriptions make the timeline and clarification queue live without
  websocket plumbing.
- Still plain Postgres with pgvector, so the schema is identical to Stack 2's
  and you can walk it out later. Supabase self-hosts - your privacy escape hatch.

**What it costs you.**
- Snapshots of a vulnerable adult sit on rented infrastructure. Solvable via
  self-hosting or on-prem evidence with event-only sync, but decide it
  deliberately rather than by default.
- A managed platform's opinions become yours. Convex is the TypeScript-native
  alternative but has no native vector support, which this project needs.
- Easy to build a polished caregiver UI over a memory engine that does not work.

**First move.** Only reach for this once `last-seen` already returns a correct
answer with evidence from a local database. This stack adds users, not memory.

---

## Recommendation

**Stack 1 this week.** It *is* the five-day sprint, and its whole job is to
prove the memory loop with fake rows before a camera is involved.

**Then Stack 3.** A month spent rebuilding motion gating and tracking is a month
not spent on the thing nobody else has. Keep Stack 2's interfaces throughout, so
Frigate is a perception *adapter* and not a dependency. The moment its
class-level model fights instance identity, swap in your own YOLO26 + DINOv3
worker without touching the schema.

**Stack 4 is where the shipped product lands**, not where it starts. Validate a
small local VLM on real captures long before buying a Jetson.

**Stack 5 only when a caregiver who is not you needs a login.**

One thing worth resisting: the brief's Layer 3 knowledge graph. Temporal graph
engines (Graphiti, Zep) are genuinely good now, but a bi-temporal graph answers
questions you do not have yet. Event memory first - the brief already says so.

---

## Sources

- [Ultralytics YOLO26: the new standard for edge-first Vision AI](https://www.ultralytics.com/blog/ultralytics-yolo26-the-new-standard-for-edge-first-vision-ai)
- [DINOv3 visual search (FiftyOne)](https://docs.voxel51.com/tutorials/dinov3.html) - [Finding the best embedding model](https://voxel51.com/blog/finding-the-best-embedding-model-for-image-classification)
- [SAM 3: Segment Anything with Concepts](https://arxiv.org/abs/2511.16719) - [Ultralytics SAM 3 docs](https://docs.ultralytics.com/models/sam-3)
- [Frigate semantic search](https://docs.frigate.video/configuration/semantic_search/) - [Frigate on GitHub](https://github.com/blakeblackshear/frigate)
- [pgvector vs Qdrant vs Milvus, 2026](https://dev.to/linou518/choosing-the-foundation-for-your-rag-system-pgvector-vs-qdrant-vs-milvus-2026-4i5o)
- [Choosing edge AI hardware for 2026](https://medium.com/cvrealtime/choosing-the-right-edge-ai-hardware-for-your-2026-computer-vision-application-2f382b779af8) - [Jetson Orin Nano vs Raspberry Pi 5](https://edgeaistack.ai/blog/jetson-orin-nano-vs-raspberry-pi-5-ai/)
- [ESP32-S3 vs P4 selection guide, 2026](https://www.elecrow.com/blog/esp32-s31-vs-s3-vs-p4-complete-2026-selection-guide.html)
- [SmolVLM](https://huggingface.co/blog/smolvlm) - [VLMs on edge devices](https://learnopencv.com/vlm-on-edge-devices/)
- [Ollama vs llama.cpp vs vLLM in 2026](https://dev.to/thurmon_demich/ollama-vs-llamacpp-vs-vllm-which-should-you-use-in-2026-10gp)
- [Convex vs Supabase](https://www.bytebase.com/blog/convex-vs-supabase/)
- [NVIDIA VSS blueprint](https://github.com/NVIDIA-AI-Blueprints/video-search-and-summarization) - the enterprise version of this problem, worth reading for its three-tier split

Prices, model versions and licences move fast. Verify before committing budget.
