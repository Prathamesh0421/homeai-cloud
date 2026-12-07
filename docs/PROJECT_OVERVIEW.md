# HomeAI Cloud — Project Overview

**Course:** CMPE 281 · Cloud Technologies · SJSU · Fall 2026  
**Team:** Ekant Kapgate (C1) · Prathamesh Ravindra Sawant (C2) · Renuka Prasad Patwari (C3) · Mohit Manoj Barade (C4)  
**Live demo:** http://44.226.166.194  

This is the single whole-project overview. Deeper detail lives in `docs/01_ARCHITECTURE.md`, `docs/02_CONTRACTS.md`, and each component plan under `docs/components/`.

---

## 1. What it is

HomeAI Cloud is a **multi-tenant smart-home safety platform**. Short audio/video clips from home “camera feeds” are uploaded, classified with the pre-trained **YAMNet** audio model, turned into **alerts** by rules, and emailed to emergency contacts. Owners act on alerts in a shared web console.

**One line:** Know when a home needs help, without watching every camera.

| | |
|---|---|
| **Who it is for** | House owners / caregivers, IoT staff, cloud operators |
| **Why it matters** | Senior-care and multi-home operators get safety awareness without staffing someone to watch every feed |
| **Stack** | Python 3.11 + FastAPI · React 18 + TypeScript · PostgreSQL (RDS) · MongoDB · S3 · SNS · Secrets Manager · Docker Compose on EC2 |

---

## 2. The problem

| Gap | Why it hurts |
|---|---|
| Many organizations share one platform | Tenant A must never see Tenant B’s data |
| Raw clips alone | Caregivers need ranked alerts, not a wall of media |
| Fragmented tools | Auth, settings, AI, rules, and email must feel like one product |

---

## 3. How it works (clip → alert)

```mermaid
flowchart LR
  A[Upload clip] --> B[C1 IoT]
  B --> C[S3 + queued media_events]
  C --> D[C3 worker · YAMNet]
  D --> E[C2 rules + quiet hours]
  E -->|critical / high| F[SNS email + Alert View link]
  E --> G[Owner dashboard · ack / resolve]
```

1. **C1** — IoT staff register houses, rooms, and feeds; a clip is uploaded to **S3** and queued in MongoDB.  
2. **C3** — A worker runs **YAMNet**, maps classes to home safety labels, stores an `ai_detection`.  
3. **C2** — Evaluates alert rules (thresholds, severity, quiet hours, C4 settings). Matching detections open an **alert**.  
4. **SNS** — Critical/high alerts email emergency contacts with a signed 24-hour **Alert View** link (no login).  
5. **Console** — Owners acknowledge, mark false positive, or resolve; C4 provides login, settings, and dashboards.

---

## 4. The four components

| Code | Component | Owner | Owns | UI (examples) |
|---|---|---|---|---|
| **C1** | IoT Device Manager | Ekant | Houses, rooms, feeds, clip ingest (S3) | Camera feeds, houses & rooms, clip library |
| **C2** | Alert Tracking | Prathamesh | Rules, alerts, SNS emails, public Alert View | Alerts, alert detail, alert rules |
| **C3** | Database + AI | Renuka | YAMNet worker, models, records, integrity | Models, test classify, records, activity |
| **C4** | Dashboard + Auth | Mohit | Login/JWT/RBAC, settings, contacts, dashboards, app shell | Login, home overview, settings, system dashboard, tenants |

**Hard rule:** No component writes another component’s data. Cross-reads go through REST APIs or documented read-only DB roles. Every API call carries a **C4-issued JWT** (users or service clients). Others verify via **JWKS**.

```mermaid
flowchart TB
  SPA[React SPA] -->|user JWT| C1 & C2 & C3 & C4
  C3W[C3 worker] -->|service JWT| C2
  C2 -->|service JWT| C1
  C1 & C2 & C3 -->|verify JWKS| C4
  C2 -. reads settings/contacts .-> C4
```

---

## 5. Roles in the product

| Role | Example login | Lands on |
|---|---|---|
| `cloud_staff` | `ops@homeai.test` | System dashboard |
| `house_owner` | `owner.maple@acme.test` | Home overview |
| `iot_staff` | `iot@acme.test` | Camera feeds |

Password for seed users: `Demo!2026`.

---

## 6. Where it runs (AWS)

```mermaid
flowchart TB
  Users --> Caddy
  subgraph EC2
    Caddy --> c1 & c2 & c3 & c4 & worker
    mongo[(MongoDB)]
  end
  c1 & c2 & c3 & c4 --> RDS[(RDS PostgreSQL)]
  c1 & worker --> S3
  c2 --> SNS
  c1 & c2 & c3 & c4 --> SM[Secrets Manager]
```

- **EC2** — Docker Compose: Caddy (SPA + reverse proxy) + four services + C3 worker + MongoDB  
- **RDS** — PostgreSQL schemas `c1`–`c4`  
- **S3** — Clips and model artifacts  
- **SNS** — Alert emails  
- **Secrets Manager** — JWT signing key and secrets (no secrets in git)

**Final-project layout (Tier 1–2, measured):** ALB in front of an **API Auto Scaling group** (each host: Caddy + C1–C4) and a separate **worker ASG** (`c3-worker` only); MongoDB **Atlas**; images from **ECR**; logs/alarms in **CloudWatch**. Task detail: `docs/08_FINAL_DELIVERABLES.md`. Numbers below: `docs/RESULTS.md` (S-7 / S-8 / A-7 / A-10).

### Metrics snapshot (final project)

Repo-verified figures from load, failover, and scale-out runs (28 Nov – 1 Dec 2026). Prefer these over slide shorthand when both exist.

| Claim | Result | Source |
|---|---|---|
| API scale-out (ALB) | `GET /alerts` **67.7 → 135.1 req/s** at 1 → 2 API hosts; p50 ~67–68 ms; **0%** errors | `docs/RESULTS.md` S-7 |
| Evaluate latency (ALB) | `POST /alerts/evaluate` p95 **209 ms** (2,544 req / 30 s, concurrency 10); **0%** errors; under D2 target &lt; 500 ms | `docs/RESULTS.md` S-7 |
| Dashboard under load (ALB) | `GET /dashboard/summary` 1→2 copies: **8.2 → 17.2 req/s**; p95 922 → 896 ms; **0%** errors | `docs/RESULTS.md` S-7 |
| Local C2 horizontal scale | 2× C2 copies: evaluate **272 → 455 req/s** (~**1.7×**); p95 **53 → 30 ms**; **0%** errors | `docs/RESULTS.md` S-7 |
| Worker auto scale (AWS) | `BacklogPerWorker` target 5; with backlog **40**, worker ASG **1 → 2** in **~3.5 min** | `docs/RESULTS.md` A-7 |
| API ASG join time | Desired **1 → 2**; second target healthy in **~3 min** (user-data + ECR pull + compose + ALB checks) | `docs/RESULTS.md` A-7 |
| Failover (local C2) | Stop/kill 1 of 2 C2 copies under load: **0 / ~42.7k** failed requests | `docs/RESULTS.md` S-8; slides cite same |
| Failover (AWS C4 path) | Terminate 1 of 2 API instances under `GET /dashboard/summary`: **16.5%** errors for ~**38 s**, then **0%** after ALB deregisters dead target | `docs/RESULTS.md` S-8 |
| Observability | **7** CloudWatch log groups; ALB **5xx** and **unhealthy-hosts** alarms (verified OK) | `docs/RESULTS.md` A-8 |
| Integration on ALB | I-7 revocation through ALB **passed**; C2 I-2/I-3/I-6 **13 passed**; Playwright C2 lifecycle **2 passed** | `docs/RESULTS.md` A-10 |

Slides (`docs/HomeAICloud_Group3_FinalPresentation.pptx`, “Measured, not assumed”) also quote a live **~4 s** clip → SNS path on 1 Dec; treat that as a demo timing claim, not a load-table p95. Full tables and caveats stay in `docs/RESULTS.md`.

---

## 7. Tech stack (fixed)

| Layer | Choice |
|---|---|
| Backend | FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, PyMongo, boto3, APScheduler |
| AI (C3) | tensorflow-cpu, tensorflow-hub (YAMNet), soundfile, ffmpeg |
| Frontend | React 18, TypeScript, Vite, Tailwind, TanStack Query, React Router |
| Auth | RS256 JWT, JWKS, bcrypt, lockout, service tokens |
| Tests | pytest per service; Vitest on the web app; Playwright for demo flows |

---

## 8. Repo map

| Path | What |
|---|---|
| `services/c1_iot` … `c4_dashboard` | One FastAPI service per component |
| `web/` | Shared React SPA (`features/cX-…`) |
| `libs/homeai_common` | Shared auth, contracts, errors |
| `infra/` | Docker Compose, Caddy, AWS helpers |
| `docs/` | Architecture, contracts, component plans, demo runbooks |
| `AGENTS.md` | Rules for anyone (human or AI) working in the repo |

---

## 9. Grading snapshot (component demo)

| Item | Points | What graders want |
|---|---|---|
| Live demo | 3 | Required functions with **UI + backend**, unit tests, on AWS |
| Scenario video | 2 | Recorded story showing those functions |
| AI extra (C3 only) | — | Model management UI + deployment |

Demo runbooks: `docs/C1_DEMO_RUNBOOK.md`, `docs/C2_DEMO_RUNBOOK.md`, `docs/C4_DEMO_RUNBOOK.md`.

---

## 10. Read next

1. `docs/01_ARCHITECTURE.md` — flows and ownership  
2. `docs/02_CONTRACTS.md` — binding API / JWT rules  
3. `docs/components/Cx_*.md` — your component plan  
4. Root `README.md` — setup and try-it steps  

---

*HomeAI Cloud · CMPE 281 · SJSU Fall 2026*
