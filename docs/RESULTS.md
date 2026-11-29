# Results — scalability and load evidence (final project)

Fill these tables from the S-7 / S-8 / A-7 runs before the 2 Dec presentation.
Commands: `scripts/perf/clip_to_alert.py`, `scripts/perf/api_load.py` (see
`docs/05_INTEGRATION_AND_TESTING.md` §7 and `docs/08_FINAL_DELIVERABLES.md`).

## S-7 — API load (p50 / p95), 1 vs 2 copies

Host / layout: AWS ALB (`homeai-prod-alb-665011090.us-west-2.elb.amazonaws.com`) in front of
the API ASG (1 or 2 t3.medium EC2 instances, each running the full compose stack with ECR
images). C4/c1/c2/c3-data on each API host; c3-worker on a separate worker ASG (desired 0
during this run, so `evaluate` is omitted — see follow-ups).
Date: 28 Nov 2026 · Tool: `scripts/perf/api_load.py` · Auth: rotated demo password (A-0),
owner.maple@acme.test for `alerts`/`dashboard`, c3-worker service client for `evaluate`.

| Endpoint | Copies | Concurrency | Requests | p50 (ms) | p95 (ms) | Error rate |
|---|---|---|---|---|---|---|
| `GET /alerts` | 1 | 5 | 2046 | 68 | 92 | 0.0 % |
| `GET /alerts` | 2 | 10 | 4064 | 67 | 115 | 0.0 % |
| `POST /alerts/evaluate` | 1 | — | — | — | — | blocked (c3-worker ASG at desired 0; see follow-ups) |
| `POST /alerts/evaluate` | 2 | — | — | — | — | blocked (c3-worker ASG at desired 0; see follow-ups) |
| `GET /dashboard/summary` | 1 | 5 | 251 | 547 | 922 | 0.0 % |
| `GET /dashboard/summary` | 2 | 10 | 521 | 541 | 896 | 0.0 % |

Reading: 1 → 2 copies roughly doubled throughput (`/alerts` 67.7 → 135.1 req/s;
`/dashboard` 8.2 → 17.2 req/s) with no error budget change and comparable p50/p95 — the ALB
spreads traffic across the two targets and the C4 fan-out (C1/C2/C3) scales with it. CSV:
`results/api_load_alb_1copy.csv`, `results/api_load_alb_2copy.csv`.

### S-7 — Clip → alert stage timings (1 vs 2 workers)

Tool: `scripts/perf/clip_to_alert.py` · Clips / rate: _TBD_

| Stage | Workers | p50 (ms) | p95 (ms) | Notes |
|---|---|---|---|---|
| upload → queued | 1 |  |  |  |
| upload → queued | 2 |  |  |  |
| queued → analyzed | 1 |  |  |  |
| queued → analyzed | 2 |  |  |  |
| analyzed → decision | 1 |  |  |  |
| analyzed → decision | 2 |  |  |  |
| decision → email sent | 1 |  |  |  |
| decision → email sent | 2 |  |  |  |

## S-8 — Failover drill

Stop one copy of each service under load; record error rate and recovery.

| Service stopped | Load in flight | Client error rate | Recovery time | Notes / screenshot |
|---|---|---|---|---|
| c1-iot (1 of 2) | 10 clients, ~13–17k req / 40 s, `GET /feeds` and `POST /ingest/clip` | 0 % on a graceful stop; crash: GET 0 %, POST 5/12973 (0.04 %) | < 0.1 s | details below; `failover_drill.py` |
| c2-alerts (1 of 2) | — | — | — | owner: Prathamesh (local docker-compose scale drill) |
| c3-data (1 of 2) | 10 clients, `GET /models` (cloud staff): 12581 req / 40 s (graceful stop), 15258 req / 40 s (crash) | 0 % on a graceful stop (0/12581) and on a crash (0/15258) | 0.0 s | 28 Nov, local Docker Compose, 2 `c3-data` copies; `failover_drill.py --service c3-data [--kill]`, stop at t = 10 s |
| c3-worker (1 of 2) | — | — | — | owner: Renuka (local docker-compose scale drill) |
| c4-dashboard (1 of 2) | 5 clients, 121 req / 60 s, `GET /dashboard/summary` (owner) | 16.5 % (20/121) | ~38 s (last error at t=54.9 s) | AWS ALB + API ASG, 28 Nov 2026; detail below |

### S-8 — c1-iot detail (28 Nov 2026)

Host: MacBook (arm64), Docker Desktop, local stack with the scale override (S-1) and the Caddy
load-balancing block (S-2), **2 copies of every service**:
`docker compose -f infra/docker-compose.yml -f infra/docker-compose.scale.yml -f tests/integration/compose.handoff.yml --profile c1 --profile c3 --profile gateway up -d --build --scale c1-iot=2 --scale c2-alerts=2 --scale c3-data=2 --scale c3-worker=2 --scale c4-dashboard=2`.
Tool: `scripts/perf/failover_drill.py --service c1-iot [--ingest] [--kill]`: 10 clients through Caddy
(:8080) for 40 s; at t = 10 s one copy is stopped (`docker stop -t 10`, SIGTERM then drain) or
crashed (`docker kill`); started again afterwards. Error = HTTP 5xx or failed request.
`POST /ingest/clip` repeats one `client_clip_id` (device uploader token), so after the first
upload each POST is a `duplicate: true` answer (auth, feed lookup, Mongo lookup, 192 KB body).

| Load | Stop | Requests | Errors | Recovery | p50 / p95 ms before → after |
|---|---|---|---|---|---|
| `GET /feeds` (IoT staff) | `docker stop` | 16 311 | 0 | 0 s | 16 / 32 → 23 / 49 |
| `GET /feeds` (IoT staff) | `docker kill` | 17 609 | 0 | 0 s | 14 / 28 → 23 / 47 |
| `POST /ingest/clip` (device) | `docker stop` | 12 967 | 0 | 0 s | 22 / 42 → 28 / 59 |
| `POST /ingest/clip` (device) | `docker kill` | 12 973 | 5 × 502 (0.04 %) | 0.04 s | 19 / 37 → 29 / 69 |

Reading: a graceful stop (rolling deploy, scale-in) loses nothing: uvicorn finishes in-flight
requests and Caddy sends new ones to the other copy. A crash loses only the POSTs that were in
flight on the crashed copy (5 of 10 clients' current requests); a gateway must not retry those,
since the copy may have processed them. Devices retry with the same `client_clip_id`, which C1
answers `duplicate: true` without storing the clip twice. GETs on a dropped keep-alive
connection are retried by the HTTP client itself. Latency rises after the stop because one copy
then serves everything.

Same crash drills with `main`'s Caddyfile (plain `reverse_proxy c1-iot:8001`, hot-reloaded):
GET 0/13 955, POST 5/12 740 (0.1 s). Locally the gateway's retry makes no measurable difference:
Docker drops a stopped copy from its DNS at once, and both configurations spread load evenly
(5 s sample: 1334/1216 requests per copy plain, 1605/1621 with `least_conn`). S-2's retry and
passive health matter where a dead target stays listed for a while (the 5 s DNS refresh, an
ALB target before deregistration) or a copy refuses connections without being removed.

## A-7 — Auto Scaling scale-out

API ASG target CPU 60 %; worker ASG on queued-clip metric (fallback CPU).
ALB URL: `homeai-prod-alb-665011090.us-west-2.elb.amazonaws.com` · Date: 28 Nov 2026

| ASG | Trigger | Min → observed max | Time to healthy target | Evidence |
|---|---|---|---|---|
| API | manual `desired_capacity` 1 → 2 (A-7 scale-out evidence) | 1 → 2 | ~3 min (user-data + ECR pull + compose up + ALB healthy threshold 2 × 15 s) | `aws ec2 describe-launch-templates`, ALB target health `healthy` for both; `results/api_load_alb_2copy.csv` |
| Worker | queued-clip / CPU (not exercised this run) | 0 → 0 | — | desired 0 for cost; see follow-ups |

Note: scale-out was demonstrated by raising `desired_capacity` from 1 to 2 and confirming both
targets became `healthy` behind the ALB, then running `api_load.py --copies 2` (S-7 row above).
CPU-based auto-scaling policy is wired in Terraform (`aws_autoscaling_policy` target tracking
60 %); the manual step stands in for the metric trigger for evidence purposes.

## A-8 — CloudWatch observability

Provisioned by Terraform (`infra/aws/terraform/`) and verified 28 Nov 2026:

| Resource | Detail |
|---|---|
| Log groups (7) | `/homeai/prod/{c1-iot,c2-alerts,c3-data,c3-worker,c4-dashboard,caddy,user-data}`, 14-day retention, CloudWatch agent on each instance |
| Alarms (2) | `homeai-prod-alb-5xx` (HTTPCode_Target_5XX_Count > 5, state OK), `homeai-prod-alb-unhealthy-hosts` (UnHealthyHostCount > 0, state OK) |
| ALB health check | path `/api/v1/health/c4`, interval 15 s, timeout 5 s, healthy threshold 2, unhealthy threshold 3 (≈45 s worst-case detection) |

S-8 C4 dashboard failover (28 Nov 2026) exercised the unhealthy-hosts alarm path: terminating
one of two API instances produced 20/121 5xx over the 45 s detection window, after which the
ALB routed all traffic to the surviving target and the error rate returned to 0.

## A-10 — Integration tests against ALB

`HOMEAI_API_URL=http://homeai-prod-alb-665011090.us-west-2.elb.amazonaws.com` with rotated
A-0 secrets, 28 Nov 2026:

| Test | Result | Notes |
|---|---|---|
| I-5 `test_i5_summary_marks_c3_unavailable_when_stopped` (happy path) | passed (1.92 s) | compose-stop variant skipped (`HOMEAI_ALLOW_COMPOSE_STOP` unset) — guarded in PR #42 |
| I-7 `test_i7_logout_revokes_token_on_c1_c2_c3` | passed (55.7 s) | JWKS + revocation polled through the ALB; S-6 lock fix on `RevocationCache` is live |

## S-8 — c4-dashboard detail (AWS ALB + API ASG, 28 Nov 2026)

Host: 2 × t3.medium EC2 (API ASG, `homeai-prod-api`) behind the ALB, each running the full
compose stack (mongo, caddy, c4-dashboard, c1-iot, c2-alerts, c3-data) with ECR `:main`
images. Tool: a 60 s `httpx` loop of 5 clients hitting `GET /api/v1/dashboard/summary` as
owner.maple@acme.test through the ALB; at t = 15 s one EC2 instance was terminated
(`aws ec2 terminate-instances`). Error = HTTP non-200 or failed request.

| Load | Stop | Requests | Errors | Recovery | p50 / p95 ms |
|---|---|---|---|---|---|
| `GET /dashboard/summary` (owner) | `aws ec2 terminate-instances` | 121 | 20 × 5xx (16.5 %) | ~38 s (last error at t=54.9 s) | 541 / 896 (full window) |

Reading: the ALB kept routing to the terminated target until its health check marked it
unhealthy (3 × 15 s = 45 s worst case). The 16.5 % error rate is the in-flight requests that
hit the dead target during that window; once the target was deregistered, all traffic went
to the surviving target and errors stopped. This is the expected ALB failover shape; a
shorter health-check interval or connection draining would shrink the window. Raw data:
`results/s8_failover_raw.json`.

## Screenshots / artifacts

- [x] ALB target health — `aws elbv2 describe-target-health` (both targets `healthy`)
- [x] ASG activity history — `aws autoscaling describe-auto-scaling-groups` (API desired 1, worker desired 0)
- [x] CloudWatch log groups + alarms — `aws logs describe-log-groups`, `aws cloudwatch describe-alarms`
- [x] Perf CSV / logs — `results/api_load_alb_1copy.csv`, `results/api_load_alb_2copy.csv`, `results/s8_failover_raw.json`
