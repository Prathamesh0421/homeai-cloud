<div align="center">

# HomeAI Cloud

**Know when a home needs help, without watching every camera.**

Multi-tenant smart-home safety on AWS: short clips → **YAMNet** labels → rule-based alerts → SNS email → role-aware console.

![Course](https://img.shields.io/badge/CMPE%20281-Cloud%20Technologies-1e3a8a)
![School](https://img.shields.io/badge/SJSU-Fall%202026-0055a2)
![Stack](https://img.shields.io/badge/FastAPI%20%2B%20React-TypeScript-3178c6)
![AI](https://img.shields.io/badge/AI-YAMNet%20%2B%20Lite-f59e0b)
![Cloud](https://img.shields.io/badge/AWS-ALB%20%C2%B7%20ASG%20%C2%B7%20RDS%20%C2%B7%20S3%20%C2%B7%20SNS-ff9900)

</div>

## Live on AWS

| | |
| --- | --- |
| **App** | [http://homeai-prod-alb-352473322.us-west-2.elb.amazonaws.com](http://homeai-prod-alb-352473322.us-west-2.elb.amazonaws.com) |
| **Login** | […/login](http://homeai-prod-alb-352473322.us-west-2.elb.amazonaws.com/login) |

> HTTP ALB (no custom TLS domain for the course deploy). Browsers may show **Not Secure** — that is expected for this graded path.

<p align="center">
  <img src="docs/readme-assets/login.png" alt="HomeAI Cloud login with demo role chips" width="900" />
</p>

[Overview](#overview) · [Architecture](#architecture) · [AWS scale-out](#aws-scale-out) · [Team](#team-and-contributions) · [Product tour](#product-tour) · [Run locally](#run-it-locally) · [Docs](#documentation)

---

## Overview

HomeAI turns camera/mic clips into ranked safety alerts for senior-care and multi-home operators — without staffing someone to watch every feed.

| | |
| --- | --- |
| **Pipeline** | Ingest (C1) → classify with YAMNet / yamnet-lite (C3) → rules + SNS (C2) → dashboards & JWT auth (C4) |
| **Latency** | Glass-break demos complete clip → email on the order of **~4 seconds** under light load |
| **Multi-tenant** | Tenant isolation on every API; owners, IoT staff, and cloud staff share one React SPA |
| **Maps** | Leaflet house pins; pin turns **red** while alerts need attention |
| **Scale** | Stateless service copies behind an **ALB** + Auto Scaling (API CPU, worker backlog) |

---

## Architecture

<p align="center">
  <img src="docs/readme-assets/architecture.png" alt="HomeAI architecture: Caddy gateway, C1–C4 services, RDS, Atlas, S3/SNS" width="960" />
</p>
<p align="center"><sub>Four FastAPI services behind one Caddy gateway; PostgreSQL schemas + MongoDB Atlas + S3/SNS.</sub></p>

<p align="center">
  <img src="docs/readme-assets/sequence-clip-to-alert.png" alt="Sequence: clip upload to SNS email in about four seconds" width="960" />
</p>
<p align="center"><sub>One clip from upload to emergency-contact email (~4 s).</sub></p>

---

## AWS scale-out

<p align="center">
  <img src="docs/readme-assets/aws-deployment.png" alt="AWS us-west-2: ALB, API ASG, worker ASG, RDS, Atlas, S3 SNS ECR CloudWatch" width="960" />
</p>
<p align="center"><sub>ALB → API ASG (Caddy + C1–C4) and worker ASG (YAMNet); RDS, Atlas, S3, SNS, Secrets Manager, ECR, CloudWatch.</sub></p>

Measured highlights (see [`docs/RESULTS.md`](docs/RESULTS.md)): ALB `GET /alerts` ~**2×** throughput with 1→2 API hosts; `POST /alerts/evaluate` p95 ≈ **209 ms**; worker ASG scales on `BacklogPerWorker`.

---

## Team and contributions

Four teammates, one component each — service, schema, and SPA pages.

| Code | Component | Owner | Highlights |
| :---: | --- | --- | --- |
| **C1** | IoT Device Manager | **Ekant Kapgate** | Houses/rooms/feeds, S3 ingest, connectivity, **Leaflet house map**, Simulate-a-device |
| **C2** | Alert Tracking | **Prathamesh Ravindra Sawant** | Rules engine, evaluate, alert lifecycle, **SNS** + signed Alert View, scale/failover evidence |
| **C3** | Data & AI | **Renuka Prasad Patwari** | YAMNet workers, **yamnet-lite**, model registry (evaluate/activate/rollback), records & integrity |
| **C4** | Dashboard & Auth | **Mohit Manoj Barade** | Login, **RS256 JWT/JWKS**, RBAC, settings/contacts, ops dashboards, **AWS/Terraform lead** |

<details>
<summary><b>What each person shipped (detail)</b></summary>

<br>

**Ekant — C1** · Front door of the pipeline: houses, rooms, feeds; clip ingest to S3 + Mongo queue; feed connectivity; **lat/lng + fleet map + Nominatim search**; red pin while alerts are open; Simulate-a-device UI; clip library.

**Prathamesh — C2** · Rules (threshold, sensitivity, quiet hours, room match); alert open → acknowledge → resolve / false positive; SNS email with 24 h signed public view; Alert Detail with evidence + map; horizontal scale and failover drills.

**Renuka — C3** · Classification workers (audio from video too); **yamnet 1.0.0** and **yamnet-lite 1.0.0** (TFLite); Model Management UI (label map, evaluate, activate, roll back, test classify); CloudWatch backlog metrics for worker ASG; records, integrity, backups; Caddy gateway ownership.

**Mohit — C4** · Auth (lockout, service clients, JWKS); tenants/users; house settings & emergency contacts; Home + Ops dashboards and SPA shell; Terraform for ALB, ASGs, ECR, CloudWatch; RDS/S3/SNS/Secrets wiring.

**Shared** · Frozen contracts ([`docs/02_CONTRACTS.md`](docs/02_CONTRACTS.md)), `libs/homeai_common`, cross-component review, integration + performance evidence in [`docs/RESULTS.md`](docs/RESULTS.md).

</details>

---

## Product tour

### House map (C1)

<p align="center">
  <img src="docs/readme-assets/houses-map.png" alt="IoT staff Houses and rooms with Leaflet map" width="900" />
</p>
<p align="center"><sub>IoT staff: Maple St and Oak Ave on the fleet map.</sub></p>

<p align="center">
  <img src="docs/readme-assets/house-location-alert.png" alt="Home location card with red pin during open alert" width="720" />
</p>
<p align="center"><sub>Owner view: Home location turns red while an alert is open.</sub></p>

### Alert detail (C2)

<p align="center">
  <img src="docs/readme-assets/alert-detail.png" alt="Alert detail with evidence, contacts, and house map" width="720" />
</p>
<p align="center"><sub>Score vs threshold, contacts notified, house pin — then acknowledge / resolve.</sub></p>

### Model management (C3)

<p align="center">
  <img src="docs/readme-assets/model-management.png" alt="Model Management: versions, health, and label map" width="900" />
</p>
<p align="center"><sub>Active model health, version history, and editable label maps before activate.</sub></p>

### Ops dashboard & settings (C4)

<p align="center">
  <img src="docs/readme-assets/system-dashboard.png" alt="Cloud staff system dashboard" width="900" />
</p>
<p align="center"><sub>Houses, feeds, alerts, detections, and recent activity across tenants.</sub></p>

<p align="center">
  <img src="docs/readme-assets/services-settings.png" alt="Services and settings for Maple St" width="900" />
</p>
<p align="center"><sub>Enabled services, quiet hours, sensitivity, emergency-contact order.</sub></p>

---

## Stack

**Backend:** Python 3.11, FastAPI, Pydantic v2, SQLAlchemy 2, Alembic, PyMongo, APScheduler, TensorFlow / TFLite (YAMNet)  
**Frontend:** React 18, TypeScript, Vite, Tailwind, TanStack Query, Recharts, Leaflet  
**Cloud:** ALB + ASGs, RDS PostgreSQL 16, MongoDB Atlas, S3, SNS, Secrets Manager, ECR, CloudWatch  
**Local:** Docker Compose, Caddy, LocalStack (S3/SNS/Secrets)

---

## Try the live demo

1. Open the [login page](http://homeai-prod-alb-352473322.us-west-2.elb.amazonaws.com/login).
2. Use a team demo account (password rotated for AWS — see Secrets Manager / [`infra/aws/ROTATE_SECRETS.md`](infra/aws/ROTATE_SECRETS.md), not the local seed string).
3. **Ops** → system dashboard & models · **IoT** → Houses & rooms map / Simulate · **Owner** → alerts + red map pin.

---

## Run it locally

Prerequisites: Docker Compose, Python 3.11, Node 20, GNU Make.

```bash
cp .env.example .env
make up && make migrate && make seed && make demo-clips
```

- App: <http://localhost:8080> · API docs: `/api/v1/docs/c1`…`/c4`
- Hot reload: `make web` → <http://localhost:5173>

Local seed password is `Demo!2026` (dev only). Roles: `owner.maple@acme.test`, `iot@acme.test`, `ops@homeai.test`, `owner.sun@sunrise.test`.

<details>
<summary><b>Useful Make targets</b></summary>

| Command | What it does |
| --- | --- |
| `make up` / `make down` | Start or stop the stack |
| `make test` / `make lint` | Tests / ruff + eslint + typecheck |
| `make token ROLE=house_owner` | Dev JWT |
| `make reset-demo` | Clear clips/alerts/detections, reseed |

</details>

---

## Documentation

| Doc | Why read it |
| --- | --- |
| [`docs/presentation/Group3-CMPE281-Homeaicloud-ppt.pdf`](docs/presentation/Group3-CMPE281-Homeaicloud-ppt.pdf) | Final presentation deck |
| [`docs/01_ARCHITECTURE.md`](docs/01_ARCHITECTURE.md) | Components and clip→alert flow |
| [`docs/02_CONTRACTS.md`](docs/02_CONTRACTS.md) | Binding API / JWT / enums |
| [`docs/08_FINAL_DELIVERABLES.md`](docs/08_FINAL_DELIVERABLES.md) | Scalability layout and task IDs |
| [`docs/RESULTS.md`](docs/RESULTS.md) | Measured load, failover, worker scale-out |
| [C1](docs/components/C1_IOT_DEVICE_MANAGER.md) · [C2](docs/components/C2_ALERT_TRACKING.md) · [C3](docs/components/C3_DATABASE_AND_AI.md) · [C4](docs/components/C4_DASHBOARD_AND_AUTH.md) | Component plans |
| [`AGENTS.md`](AGENTS.md) | Rules for contributors and coding agents |

Figures in this README live under [`docs/readme-assets/`](docs/readme-assets/) (from the final report and presentation).

## Credits

- **YAMNet** — Google Research / AudioSet (Apache 2.0 via TensorFlow Hub)
- **Map tiles** — Leaflet + OpenStreetMap contributors
- **Demo audio** — ESC-50 (CC BY-NC, academic use; fetched via `make demo-clips`, not redistributed in git)
