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

Tool: `scripts/perf/clip_to_alert.py` · Clips / rate: 100 × `cough.wav` (raises no alert) at 2/s for
the first two stages and the total (runs A and B); 10 × `glass_break.wav` (raises an alert) at 1/s for
the two alert stages (runs E and F).

Host / layout: one laptop (Mac16,12, arm64, Docker Desktop with 10 CPUs and 7.65 GiB), local Docker
Compose with the scale override and Caddy, real YAMNet, 2 `c3-data` copies, 1 copy of each other
service, `HANDOFF_MODE=call`, log notifier. 28 Nov 2026. Each run first sent 10 warm-up clips that are
not counted. One run per row.

| Stage | Workers | p50 (ms) | p95 (ms) | Notes |
|---|---|---|---|---|
| upload → queued | 1 | 27 | 83 | run A, n=100 |
| upload → queued | 2 | 30 | 237 | run B, n=100 |
| queued → analyzed | 1 | 1192 | 2002 | run A, n=100 |
| queued → analyzed | 2 | 1075 | 2085 | run B, n=100 |
| analyzed → decision | 1 | 19 | 511 | run E, n=10 (p95 = slowest) |
| analyzed → decision | 2 | 34 | 99 | run F, n=10 (p95 = slowest) |
| decision → email sent | 1 | 18 | 880 | run E, n=10; log notifier |
| decision → email sent | 2 | 24 | 129 | run F, n=10; log notifier |
| clip → handoff (total) | 1 | 1255 | 2187 | run A, n=100 |
| clip → handoff (total) | 2 | 1193 | 2264 | run B, n=100 |

Finding: at 1–2 clips/s one worker keeps up, the queue stays near zero and the D2 target (clip →
handoff p95 < 5 s) is met; the benefit of a second worker is not visible on one laptop. The proof of
worker scale-out has to come from an AWS run (A-7), which has not exercised the worker group yet.

All clips of all 8 runs reached handoff (0 failed, 0 unfinished, 0 rate-limit responses). Queue samples
at +20 / +40 / +60 s: run A 3 / 1 / 0 queued, run B 6 / 2 / 0 queued (not sampled in the other runs).
Workers reported about 205 ms average per clip; the most one worker can handle was not measured.

Other runs, 60 × `cough.wav` at 1/s (the D2 target's rate); clip → handoff p50 / p95 in ms:

| Run | Workers | queued → analyzed p50 / p95 | clip → handoff p50 / p95 |
|---|---|---|---|
| C | 1 | 1066 / 2081 | 1216 / 2206 |
| D | 2 | 1017 / 2996 | 1127 / 3868 |
| C2 (repeat of C) | 1 | 1501 / 2670 | 1640 / 2874 |
| D2 (repeat of D) | 2 | 1084 / 2084 | 1190 / 2183 |
| E (alert run) | 1 | 967 / 2058 | 1272 / 2248 |
| F (alert run) | 2 | 830 / 1928 | 1021 / 2194 |

Run D, with 2 workers, had the worst p95 (3868 ms): a burst of five neighbouring slow clips, with
slower uploads too. Its repeat D2 was faster than the 1-worker repeat C2, so the difference between 1
and 2 workers here is within run-to-run variation. The cause of such bursts was not found (shorter ones
also appear in runs A and B).

How the stages are timed: upload → queued uses the script's clock; queued → analyzed and clip → handoff
compare it with the server's `detected_at` and the worker's `handoff ok` log time (measured clock
offset within 0.03 s); the two alert stages use C2's timestamps. "Email sent" is a write by the log
notifier, not a delivered email. Raw logs and CSVs are kept by the C3 owner, outside the repo.

### S-7 on AWS after the Atlas switch: 5 clips, 1 worker (29 Nov 2026)

Tool: `scripts/perf/clip_to_alert.py`, 5 × `cough.wav` at 2/s with `--alert-clips 0`, through the
ALB, 21:16:03 to 21:16:10 UTC. One live worker. One run.

Result: 5 sent, 5 analyzed with hand-off `done`, 0 failed, 0 unfinished, 0 retried, 0 rate-limit
responses, 0 alerts. Every clip's top label was none. The queue read 0 queued and 0 processing
before and after the run, and the worker's processed count went from 0 to 5.

Atlas, read-only check after the run: all 5 clips `analyzed` with hand-off `done`, each with its
detection; queue 0; `homeai` data plus indexes 0.44 MiB, 0.085% of the M0 limit.

| Stage | p50 (ms) | p95 (ms) | Max (ms) | Notes |
|---|---|---|---|---|
| upload → queued | 260 | 1030 | 1030 | script clock |
| queued → analyzed | 2563 | 2703 | 2703 | script and server clocks (offset -0.015 s) |
| upload → detected | 2624 | 2765 | 2765 | server clock only |
| clip → handoff (total) | 4189 | 4752 | 4752 | approximate, checked every 2 s |
| analyzed → decision | not measured | not measured | not measured | no alert clips |
| decision → email sent | not measured | not measured | not measured | no alert clips |

Limits: n=5, so p95 is the slowest clip. The ALB was HTTP only. There was one worker, so this says
nothing about scale-out. `cough.wav` gets no label here (cough threshold 0.55), so the alert path was
not exercised. The "clip → handoff" times come from checks every 2 s and are approximate. This is a
check that AWS works through Atlas, not a load measurement. Raw log and CSV are kept by the C3
owner, outside the repo.

## S-8 — Failover drill

Stop one copy of each service under load; record error rate and recovery.

| Service stopped | Load in flight | Client error rate | Recovery time | Notes / screenshot |
|---|---|---|---|---|
| c1-iot (1 of 2) | 10 clients, ~13–17k req / 40 s, `GET /feeds` and `POST /ingest/clip` | 0 % on a graceful stop; crash: GET 0 %, POST 5/12973 (0.04 %) | < 0.1 s | details below; `failover_drill.py` |
| c2-alerts (1 of 2) | 10 clients, ~14–15k req / 40 s, `GET /alerts` and `POST /alerts/evaluate` | 0 % (stop and crash, GET and POST) | 0 s | local scale drill, 29 Nov 2026; details below |
| c3-data (1 of 2) | 10 clients, `GET /models` (cloud staff): 12581 req / 40 s (graceful stop), 15258 req / 40 s (crash) | 0 % on a graceful stop (0/12581) and on a crash (0/15258) | 0.0 s | 28 Nov, local Docker Compose, 2 `c3-data` copies; `failover_drill.py --service c3-data [--kill]`, stop at t = 10 s |
| c3-worker (1 of 2) | 100 clips at 2/s (`cough.wav`) | 0 clips lost or failed (0/100) on a graceful stop and on a crash | stop: no clip delayed or retried; crash: the one clip held by the killed worker took 123 s (others ≤ 2.4 s) | 28 Nov, local Docker Compose; `clip_to_alert.py --stop-container … [--kill]`; details below |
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

### S-8 — c3-worker detail (28 Nov 2026)

Host and layout as the clip → alert runs above, with 2 workers. A worker has no web endpoint, so the
drill uses `clip_to_alert.py --clips 100 --rate 2 --warmup 10 --timeout 240 --stop-container <worker 2>
--stop-at 20` (plus `--kill` for the crash): from 20 s into the uploads, the worker is stopped the first
time the deployment panel shows 2 clips in `processing`. One run each.

| Stop | At | Sent / finished / failed | Held by that worker afterwards | Retried clips | Longest clip → handoff | p95, all clips |
|---|---|---|---|---|---|---|
| `docker stop -t 10` | +21.3 s | 100 / 100 / 0 | 0 | 0 | 3002 ms | 2644 ms |
| `docker kill` | +22.3 s | 100 / 100 / 0 | 1 | 1 (2 attempts, finished by the other worker) | 122 952 ms (other 99: 2352 ms) | 2210 ms |

Reading: on a graceful stop the command returned after 4.5 s with a clean exit and the worker left no
clip claimed. A killed worker's clip stays `processing` until the 120 s visibility timeout passes, then
another worker claims it again (at most 3 attempts), so it is delayed, not lost. No 429 responses and no
tracebacks; both `c3-data` copies stayed healthy. After each drill the stopped worker was started again
and the I-8 test passed with both workers taking clips.

## A-7 — Auto Scaling scale-out

API ASG target CPU 60 %; worker ASG on `HomeAI/C3` `BacklogPerWorker` (Average, target 5; fallback CPU 60 %).
ALB URL: `homeai-prod-alb-665011090.us-west-2.elb.amazonaws.com` · Dates: 28 Nov 2026 (API), 30 Nov 2026 (worker)

| ASG | Trigger | Min → observed max | Time to healthy target | Evidence |
|---|---|---|---|---|
| API | manual `desired_capacity` 1 → 2 (A-7 scale-out evidence) | 1 → 2 | ~3 min (user-data + ECR pull + compose up + ALB healthy threshold 2 × 15 s) | `aws ec2 describe-launch-templates`, ALB target health `healthy` for both; `results/api_load_alb_2copy.csv` |
| Worker | `BacklogPerWorker` target tracking (target 5) | 1 → 2 | ~3.5 min from first `BacklogPerWorker=40` datapoint (01:50Z) to second instance InService (01:53:48Z); new host user-data finished 01:55Z | CloudWatch `HomeAI/C3` (`results/a7_backlog_per_worker.json`, `results/a7_queued_clips.json`); ASG activity `TargetTracking-…-AlarmHigh` → desired 1→2 launching `i-0b2ee48a79a90f534` (`results/a7_worker_scale_activities.json`) |

### Worker backlog scale-out drill (30 Nov 2026 UTC)

1. Confirmed `c3-worker` only on the worker host (`964d4f65a9d8` / `homeai-c3-worker-1` on `i-00ffb04575314b01f`); none on the API host.
2. Stopped **only** the `c3-worker` container (host stayed InService).
3. Uploaded 40 non-alert clips (`scripts/perf/clip_to_alert.py --clips 40 --rate 5 --alert-clips 0`) against the ALB. With the worker stopped, `QueuedClips` / `BacklogPerWorker` held at **40** for several one-minute samples (`ActiveWorkers` 0).
4. Target-tracking policy `homeai-prod-worker-backlog` alarmed and raised desired capacity **1 → 2**; second instance `i-0b2ee48a79a90f534` launched and completed user-data (`c3-worker` up).
5. Restarted `c3-worker` on the original host (`964d4f65a9d8`). Desired set back to **1** after evidence for cost.

API note (28 Nov): scale-out was also shown by raising `desired_capacity` 1 → 2 and confirming both ALB targets healthy, then `api_load.py --copies 2`.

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

### A-10 on AWS: C3 tests

Target: the ALB over HTTP (`HOMEAI_API_URL` and `E2E_BASE_URL` set to it). Before the runs, the queue was
empty, one worker was live and 1.0.0 was the active model.

| Test | Result | Notes |
|---|---|---|
| B1 `tests/integration/test_c3_tenant_isolation.py` (I-6, C3 part, 16 tests) | first full run: 15 passed, 1 failed (78 s); the fixed test passed alone in a re-run (11 s) | The failure was a stale assertion in `test_iot_staff_lists_show_only_their_tenant`. It allowed two houses, and the stack has four Acme houses. Isolation held: IoT staff saw only Acme houses and nothing of Sunrise or Pine. The fix is in PR #61. The whole file has not been run in one go since the fix. |
| B2 `web/e2e/c3-model-activate.spec.ts` | 1 passed (21 s) | Ops created a model version, evaluated it on `eval-v1` (8 clips), activated it and rolled back, through the web page. 1.0.0 was active again afterwards. |

Left on the stack:

- B1: four Glass break alerts across the two runs (two per run, one in Maple and one in Pine). All are
  resolved. Each run also left one clip and one detection per house. Each Maple alert also sent in-app and
  email notifications. Delivery was not checked.
- B2: one retired model version and one stored evaluation. 1.0.0 is active again, with a new activation time.

The new model was active for under a second, so the worker probably did not load it. Model reload on AWS was
not checked.

Not run: I-8 (`test_c3_worker_scale.py`). It needs two workers, the stack had one, and worker scale-out is
covered by A-7. The E2E run and the other components' specs were not part of this C3 pass.

The raw logs, the HTML report and the video are kept by the C3 owner outside the repo.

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

## B4 — Backup / restore drill (AWS, 30 Nov 2026)

On-demand backup on the worker host (`python -m app.jobs.backup`) wrote
`s3://homeai-cmpe281-547250341198/backups/2026-11-30/` (`c3_pg.dump`,
`mongo/{ai_detections,activity_patterns,worker_heartbeats}.archive.gz`,
`c3_media_events_fields.json`). Artifacts downloaded to `results/b4-restore/`;
mongo archives pass `gzip -t`; media_events fields JSON parses (45 docs). Live Atlas
was not restored with `--drop` (would wipe demo detections). Procedure matches
`services/c3_data/README.md`; unit/integration coverage remains
`tests/integration/test_backup_restore.py`. Notes: `results/b4_restore_drill.md`.

## Screenshots / artifacts

- [x] ALB target health — `aws elbv2 describe-target-health` (both targets `healthy`)
- [x] ASG activity history — API 1→2 (28 Nov); worker backlog 1→2 (30 Nov, `results/a7_worker_scale_activities.json`)
- [x] CloudWatch log groups + alarms — `aws logs describe-log-groups`, `aws cloudwatch describe-alarms`
- [x] Perf CSV / logs — `results/api_load_alb_1copy.csv`, `results/api_load_alb_2copy.csv`, `results/s8_failover_raw.json`
- [x] Worker backlog scale — `results/a7_backlog_per_worker.json`, `results/a7_queued_clips.json`, `results/a7_worker_backlog_scale.log`
- [x] B4 backup objects — `results/b4_s3_ls.txt`, `results/b4-restore/`
