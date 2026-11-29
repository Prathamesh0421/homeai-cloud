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
| `POST /alerts/evaluate` | ALB | 10 | 2544 | 102 | 209 | 0.0 % |
| `GET /dashboard/summary` | 1 | 5 | 251 | 547 | 922 | 0.0 % |
| `GET /dashboard/summary` | 2 | 10 | 521 | 541 | 896 | 0.0 % |

`evaluate` row: 29 Nov 2026, through the same ALB with c3-worker started on the API host for the
window (the worker ASG would use a different Mongo until Atlas, A-2), so C3 hands detections to C2.
`api_load.py --endpoints evaluate,alerts --concurrency 10 --duration 30` re-sends one stored
no_alert detection (`cough.wav`, `no_rule_match`): the full rule path, no alert or email. In the same
run `GET /alerts` gave 2738 requests, p50 96 / p95 190 ms, 0 %. p95 209 ms is inside D2's
`/alerts/evaluate` target (< 500 ms).

`POST /alerts/evaluate`, local scaled stack instead (MacBook arm64, Docker Desktop, S-1 override +
S-2 Caddy, 2 copies of every service, `HANDOFF_MODE=call`; 29 Nov 2026). Both endpoints together,
10 clients for 30 s each; `evaluate` re-sends one stored no_alert detection (`cough.wav`,
`no_rule_match`: the full rule path, no alert or email), `alerts` as owner.maple@acme.test with one
open alert. Copies = c2-alerts copies (the rest stay at 2):

| Endpoint | Copies | Concurrency | Requests | p50 (ms) | p95 (ms) | Error rate |
|---|---|---|---|---|---|---|
| `POST /alerts/evaluate` | 1 | 10 | 8171 | 35 | 53 | 0.0 % |
| `POST /alerts/evaluate` | 2 | 10 | 13638 | 21 | 30 | 0.0 % |
| `GET /alerts` | 1 | 10 | 8960 | 32 | 50 | 0.0 % |
| `GET /alerts` | 2 | 10 | 14022 | 20 | 34 | 0.0 % |

Reading: a second C2 copy gives 1.7× the throughput (evaluate 272 → 455 req/s) at a lower p95,
well inside D2's `/alerts/evaluate` target of p95 < 500 ms. One copy is one uvicorn process (no
`--workers`), so a second copy adds a process; Postgres and Mongo stay shared. Local numbers
are not comparable with the ALB rows above (no network hop, different hardware).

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
| c2-alerts (1 of 2) | 10 clients, ~14–15k req / 40 s, `GET /alerts` and `POST /alerts/evaluate` | 0 % (stop and crash, GET and POST) | 0 s | local scale drill, 29 Nov 2026; details below |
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

### S-8 — c2-alerts detail (29 Nov 2026)

Host and layout as the c1-iot drill (MacBook arm64, `-f infra/docker-compose.scale.yml -f
tests/integration/compose.handoff.yml`, 2 copies of every service), seeded with `scripts/seed.py`;
one real alert raised first (glass_break.wav through C1 → C3 → C2, 0.557). GET:
`failover_drill.py --service c2-alerts` (10 clients, 40 s, one copy stopped at t = 10 s, started
again after). POST: `api_load.py --endpoints evaluate` (10 clients, 40 s) with `docker kill` on one
copy about 10 s in; the hand-off C3 sends, so the case a client does not retry by itself.

| Load | Stop | Requests | Errors | Recovery | p50 / p95 ms before → after |
|---|---|---|---|---|---|
| `GET /alerts?status=open` (owner) | `docker stop` | 13 817 | 0 | 0 s | 19 / 30 → 32 / 52 |
| `GET /alerts?status=open` (owner) | `docker kill` | 13 680 | 0 | 0 s | 19 / 30 → 32 / 54 |
| `POST /alerts/evaluate` (c3-worker) | `docker kill` | 15 251 | 0 | 0 s | 24 / 45 over the whole run |

Reading: as for C1, a graceful stop loses nothing. The crash also lost no POST this time: an
evaluate takes ~24 ms, so few are in flight on the killed copy at the instant it dies (C1's
192 KB uploads take longer, 5 of 12 973 were lost). It can still happen; it is safe because
`POST /alerts/evaluate` is idempotent on `detection_id` (C2 plan §4.1), and C3's hand-off client
retries a 502/503/504 itself (2/4/8 s) and its integrity job re-sends a hand-off left `pending`, so
a retried evaluate answers `duplicate` instead of raising a second alert. Shared state held across copies: the alert-view rate limit counts in Postgres
(S-5), migrations take an advisory lock (S-3), and the retry/sync jobs run on one copy at a time
(advisory locks).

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
| I-2, I-3 `test_c2_detections.py` + I-6 `test_c2_tenant_isolation.py` (C2) | 13 passed (20.8 s), 29 Nov | real clips through C1 → C3 (c3-worker on the API host for the window) → C2: glass_break 0.557 → intrusion/high, duplicate on resend; cough.wav no label, dog 0.722 held in quiet hours; contact order, sensitivity; Sunrise/Oak owners never see Maple's alert (lists, stats, by id 403, actions 403, staff routes 403) |
| Playwright `c2-alert-lifecycle.spec.ts` | 2 passed, 1 skipped (11.1 s), 29 Nov | owner opens, acknowledges and resolves a real alert; ops room rule + duplicate 409. Public alert-view test skipped: its `view_link` only exists with `DEMO_MODE=1` (off on AWS outside the demo window) |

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
