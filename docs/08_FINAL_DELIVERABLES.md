# 08 — Final deliverables plan (integrated demo, scalability, final report)

The plan for everything after the component demos (11 Nov 2026). It turns the cloud design we submitted in
Deliverable #1 (**SRS v3 §7.3** and the **System Design Document (D1) §3**, both in `docs/deliverables/`) into
tasks, owners and acceptance checks. `06` §6 lists the headline items; this file is the detail.
**Read it before picking up any final-project task.**

Agreed 21 Nov 2026 (scope decision, see §2). Owners marked *(proposed)* are confirmed at the next team sync.

## 1. Deliverables and dates
| Deliverable | What | Date | Who |
|---|---|---|---|
| **D4 — Integrated demo / final presentation** | Group scenario E2E-1 live on AWS, scalability shown live, slides | **Wed 2 Dec 2026** | team |
| **D5 — Final package** | IEEE-format report (updates D1/D2 where the build changed), code, videos, `docs/RESULTS.md` | **Fri 11 Dec 2026** (course update; SRS §8 said 16 Dec) | team |

**Everything in Tier 1 and Tier 2 (§4–5) is built, deployed and measured before the 2 Dec presentation**, so
the live demo shows the scaled layout on AWS. The time after 2 Dec is only for the final package: writing the
report from the evidence already collected, fixing what the presentation feedback asks for, and tearing down AWS
after grading. No new infrastructure work is planned after the freeze.

Working dates: code complete and measured by **Sun 29 Nov** (freeze), rehearse **30 Nov – 1 Dec**, present
**2 Dec**, final package by **11 Dec**. Thanksgiving is Thu 26 Nov.

## 2. What the submitted design promises, and the scope we build
SRS v3 objective 6: *"Run on Amazon EC2, with a documented design for load balancing, scalability and
multi-tenancy."* SRS §7.3 and D1 §3.1 describe the production layout and say the demo may run on one EC2 with a
reverse proxy *"in place of the load balancer; the application is stateless, so moving to the load-balanced
layout changes instance counts and not code."* The team decided (21 Nov) to **prove that claim and deploy the
load-balanced, auto-scaled layout on AWS**, and to document the rest of D1 as the production target:

| Tier | Scope | Status |
|---|---|---|
| **1 — Horizontal scaling (built)** | Every service runs as N copies behind a load balancer on one host; no per-copy state; measured 1 vs 2 copies | to build: §4 (S-tasks) |
| **2 — AWS load balancing and auto scaling (built)** | ALB, Auto Scaling groups, HTTPS, CloudWatch, MongoDB off the host, images in a registry, as code | to build: §5 (A-tasks) |
| **3 — Production target (documented only)** | SQS hand-offs, Redis/ElastiCache, WebSockets, Multi-AZ RDS + read replica, NAT gateways, bastion, KMS, Glacier, Edge Hub, YOLOv8n video, SMS/escalation | report §7 explains why and how it would be added |

Tier 3 is not built because it changes the agreed contracts (`02` §4: REST and Mongo hand-offs, not SQS) in all
four components, or adds ~$150–300/month of AWS cost, and cannot be finished by 2 Dec.

### 2.1 D1 element → what we deploy
| D1 element (§3.1 table) | Deployed for D4 | Task |
|---|---|---|
| Route 53 + ACM, TLS 1.2+ at the ALB | ACM certificate on a team domain; HTTP→HTTPS redirect | A-6 |
| Application Load Balancer, path routing, `/health` checks | ALB → API target group (Caddy routes paths on each instance) | A-5 |
| API tier: EC2 Auto Scaling, t3.medium, min 2 / max 6, CPU 60 % | API ASG, min 1 / max 3 for cost (raise to 2 for the demo), CPU 60 % | A-7 |
| AI worker tier: Auto Scaling, c6i.xlarge, backlog-based | Worker ASG t3.medium (YAMNet only), min 1 / max 2, backlog metric (fallback CPU) | A-7, S-7 |
| RDS PostgreSQL (Multi-AZ + read replica) | Existing RDS db.t4g.micro, single-AZ (Tier 3: Multi-AZ, replica) | — |
| MongoDB Atlas replica set | MongoDB Atlas M0 (3-node replica set, free tier) | A-2 |
| ElastiCache Redis | not built (Tier 3); shared state lives in PostgreSQL instead (S-5) | — |
| S3 media bucket | existing bucket, shared by all instances | — |
| SQS queues + DLQs | not built (Tier 3); hand-offs stay REST + Mongo claims (`02` §4) | — |
| SNS / SES | SNS email (existing) | — |
| NAT gateway, bastion | not built (Tier 3); instances in public subnets, SG-restricted, SSH from team IPs | — |
| CloudWatch, Secrets Manager, ECR | CloudWatch logs + alarms; Secrets Manager (existing); ECR images | A-3, A-8 |

## 3. Rules for every final-project task
- Same rules as `AGENTS.md`: feature branch + PR, the owner of the touched folder reviews, CI green.
- **Nothing is created in AWS except by Mohit** (AWS lead; other members' IAM users are view-only). Others
  write the infrastructure code and the runbook; Mohit reviews and applies it.
- Infrastructure code lives in `infra/aws/` (Terraform, see A-1). No secrets or state files in git.
- **The repo is public**: rotate the service-client secrets and demo passwords before the ALB goes live (A-0).
- Every scalability claim in the report must point at evidence: a test, a measurement in `docs/RESULTS.md`, or a
  screenshot of the AWS console.

## 4. Tier 1 — horizontal scaling (S-tasks)
Goal: `docker compose ... up --scale c1-iot=2 --scale c2-alerts=2 --scale c3-data=2 --scale c3-worker=2
--scale c4-dashboard=2` works on one host, and every request still succeeds when one copy is stopped.

Audit (21 Nov): JWT on every request, all data in RDS/Mongo/S3; C1 ConnectivityMonitor and C2 jobs already take
a Postgres advisory lock; C3 workers claim clips atomically. Blocking items are S-1…S-6.

| ID | Task | Owner | Files | Done when |
|---|---|---|---|---|
| S-1 | Compose scale override: no fixed host ports for the app services, `--scale` safe; the dev file keeps its ports for Vite | Renuka *(proposed)*; built by Ekant 28 Nov (PR for Renuka's review) | `infra/docker-compose.scale.yml`, `03` §5 | `up --scale <svc>=2` starts two healthy copies of every service |
| S-2 | *(built by Ekant 28 Nov, PR for Renuka's review; no `unhealthy_status`, see the Caddyfile comment)* Caddy as the load balancer on each host: `dynamic a <service> <port>` upstreams (Docker DNS, `refresh 5s`), `lb_policy least_conn`, passive health checks (`fail_duration`, `max_fails`, `unhealthy_status 5xx`), `lb_try_duration` retries. Active health checks do not run for dynamic upstreams (Caddy docs) | Renuka *(proposed)* | `infra/caddy/Caddyfile` | requests spread over both copies (logs); stopping one copy gives no client errors after the retry window |
| S-3 | Migrations safe with N copies: each service's `alembic/env.py` takes `pg_advisory_lock(<per-service key>)` before `upgrade` (every copy runs `RUN_MIGRATIONS=1` on start) | each owner in their service | `services/cX_*/alembic/env.py` | 2 copies of a fresh service start with no migration error (C3 done 28 Nov: two fresh `c3-data` copies start healthy, one migrates and the other finds the database at head) |
| S-4 | Scheduled jobs run once: C3 scheduler (backup, integrity, activity rollup) takes a Postgres advisory lock per run like C1/C2 (the `C3_SCHEDULER_ENABLED=false` flag cannot differ between `--scale` copies) | Renuka | `services/c3_data/app/scheduler.py` | with 2 copies each nightly job writes one result (done 28 Nov: all three jobs run under the lock, lock wrapper tested; live with 2 workers the integrity job wrote one report and the other copy skipped) |
| S-5 | Shared rate limits: C2 public alert view (60/min/IP) and C3 records limiter count in PostgreSQL (fixed-window counter table, upsert) instead of process memory; the client IP must survive Caddy and the ALB (`X-Forwarded-For`, trusted proxies) | Prathamesh (C2), Renuka (C3) | `app/services/rate_limit.py`, a migration each | the limit holds across 2 copies (test with two app instances) (C3 done 28 Nov: two app instances and 2 live copies share one 60/min count; the C3 limit is keyed by user id, so the `X-Forwarded-For` requirement applies to C2 only) |
| S-6 | Per-copy caches stay correct: C3 model cache reloads when another copy activates a model; C2 caches (HMAC key 5 min, C1 playback URLs) tolerate copies; C4 JWKS/revocation cache window documented | each owner | — | activation on copy A is used by copy B / every worker within the documented window (C3 done 28 Nov: activation reaches every worker within one heartbeat plus load time and every API copy on its next inference request; tested, and live with 2 of each) |
| S-7 | Perf and scale scripts (`05` §7): `scripts/perf/clip_to_alert.py` (stage timings) and `scripts/perf/api_load.py` (concurrent `GET /alerts`, `POST /alerts/evaluate`, `GET /dashboard/summary`); C3 publishes the queued-clip backlog as a CloudWatch metric for A-7 | Renuka + Prathamesh | `scripts/perf/`, `docs/RESULTS.md` | p50/p95 tables for 1 vs 2 copies and 1 vs 2 workers (C3 done 28 Nov: `clip_to_alert.py` and the 1 vs 2 worker table from local runs, with no visible gain from a second worker at 1–2 clips/s; the backlog metric is built and tested, off until `C3_BACKLOG_METRIC_ENABLED=true`, now on in AWS (29 Nov): `ActiveWorkers` read 1 in the CloudWatch console, and a 5-clip run on AWS after the Atlas switch finished 5 of 5; the run lasted about 7 seconds, the metric is sent once a minute, and `QueuedClips` was not checked; no screenshot was taken) |
| S-8 | Failover drill: stop one copy of each service under load (`scripts/perf/failover_drill.py`) | all | `docs/RESULTS.md` | error rate and recovery time recorded (c1-iot done 28 Nov) |

## 5. Tier 2 — AWS load balancing and auto scaling (A-tasks)
Layout: default VPC, two AZs, public subnets. ALB (HTTPS) → **API ASG** instances, each running Caddy + C1/C2/
C3-data/C4 from the same images (D1: "every instance runs the same image"). **Worker ASG** instances run only
`c3-worker`. All instances share RDS, MongoDB Atlas, S3, SNS and Secrets Manager. TLS ends at the ALB; Caddy
listens on :80 (`SITE_ADDRESS=:80`) and trusts the ALB for `X-Forwarded-For`.

| ID | Task | Owner | Done when |
|---|---|---|---|
| A-0 | Rotate secrets exposed by the public repo: `homeai/service-clients` + `c4.service_clients` hashes, demo passwords; `DEMO_MODE` only for the demo | Mohit | old dev secrets no longer mint tokens on AWS |
| A-1 | `infra/aws/terraform/` skeleton: provider, variables, outputs; local state (gitignored); `README` with plan/apply/destroy | Prathamesh *(proposed)*, Mohit reviews | `terraform validate` + `plan` clean |
| A-2 | MongoDB Atlas M0 (us-west-2): users per component (same roles as `infra/mongo` init), IP access list = instance IPs / NAT-less public IPs; move data with `mongodump`/`mongorestore` (C3 backup job); `MONGO_URL_*` from Secrets Manager | Mohit + Renuka | all services and workers use Atlas; the EC2-local Mongo is retired (C3 verified 29 Nov. From a laptop, with only the C3 API, against Atlas: connects as `c3_app`, creates its six indexes at startup, health returned 200, a test write and delete worked. On AWS: 5 of 5 clips were analyzed through Atlas, hand-off `done`. Atlas started empty; the old host's data is kept as a dump by Mohit and was not restored). Worker container `964d4f65a9d8` (`homeai-c3-worker-1`) confirmed on the worker host `i-00ffb04575314b01f` only — not on the API host (Mohit, 30 Nov) |
| A-3 | Images in ECR, one repository per service; GitHub Actions builds and pushes on merge to `main` (OIDC role, no static keys); instances pull instead of building (the C3 TensorFlow image is too slow to build at boot). Workflow: `.github/workflows/ecr-push.yml` (after green CI on `main`, or by hand; tags `:main` + `:sha-<commit>`; needs repo variable `AWS_ROLE_ARN`) | Prathamesh (CI owner) + Mohit (OIDC role) | a new instance starts from ECR images in < 5 min |
| A-4 | Launch templates + user data: install Docker, read `.env` values from Secrets Manager (instance role), pull images, `compose up` (API profile or worker profile); CloudWatch agent | Mohit *(proposed)* | a fresh instance joins healthy without SSH |
| A-5 | ALB: internet-facing, 2 AZs, target group HTTP :80 with health check `/api/v1/health/c4` (15 s, D1), least outstanding requests, deregistration delay 30 s; SGs: ALB 80/443 from anywhere, instances 80 from the ALB SG only, 22 from team IPs, RDS 5432 from the instance SG | Mohit | ALB DNS name serves the SPA and all APIs |
| A-6 | HTTPS: domain (Route 53 or external DNS) + ACM certificate, 443 listener, 80 → 443 redirect; `PUBLIC_BASE_URL` = the https URL (C2 signed links) | Mohit | `https://<domain>` works; alert emails link to it |
| A-7 | Auto Scaling: API ASG min 1 / max 3, target tracking CPU 60 %; worker ASG min 1 / max 2 on the queued-clip metric from S-7 (fallback CPU 60 %); C3 schedulers run on one API instance only (S-4 lock) | Mohit + Renuka | API: desired 1→2 recorded 28 Nov. Worker: `BacklogPerWorker` target tracking (target 5) scaled desired 1→2 on 30 Nov after stopping `c3-worker` and queuing 40 clips (`BacklogPerWorker=40` for ~3 min); ASG activity + CloudWatch in `docs/RESULTS.md` / `results/a7_*` |
| A-8 | CloudWatch: container logs (awslogs driver or agent) per service; alarms for ALB 5xx, unhealthy hosts, CPU; the $25 budget alarm from `06` §5 (create it if missing); one dashboard | Mohit | dashboard screenshot in the report |
| A-9 | Runbook `infra/aws/README.md`: apply, deploy a new version (rolling instance refresh), scale for the demo, stop to save cost, destroy after grading | Mohit + Prathamesh | another member can follow it |
| A-10 | Re-run I-tests, Playwright specs and E2E-1 against the ALB URL | all | green on the ALB URL (C3: B2 passed; B1 15 of 16, the one failure was a stale test, fixed in PR #61; see "A-10 on AWS: C3 tests" in `docs/RESULTS.md`) |

Cost guard: run the ASGs at min 1 outside test sessions, scale to 2 only for measurements and the demo, stop
everything when idle, destroy after grading (`06` §6).

## 6. Integration, E2E and polish (unchanged scope, owners)
| Item | Owner | Status 21 Nov |
|---|---|---|
| I-1 C1 → C3 | Ekant + Renuka | done (`tests/integration/test_c1_clips.py`, green locally) |
| I-2, I-3 C3/C4 → C2 | Prathamesh | done (`tests/integration/test_c2_detections.py`, green on EC2) |
| I-4 C2 → C1 clip | Prathamesh + Ekant | done (`tests/integration/test_c1_clips.py`, green locally) |
| I-5 dashboards | Mohit | done (`tests/integration/test_c4_dashboard.py`; C4 reads upstream stats with its own service token — #38; compose-stop variant gated by `HOMEAI_ALLOW_COMPOSE_STOP=1`) |
| I-6 tenant isolation | all | C1 done (`tests/integration/test_c1_tenant_isolation.py`, green locally: Sunrise owner and Oak owner vs Maple; lists, by-id 404, staff routes 403); C2 done (`tests/integration/test_c2_tenant_isolation.py`, green locally: lists and stats with Maple filters, Maple alert by id and its actions 403 and unchanged, rule/defaults/sync routes 403, user token cannot evaluate); C3 done (`tests/integration/test_c3_tenant_isolation.py`, green locally: Sunrise owner and Oak owner vs Maple on all seven record entities (lists, filters, by-id 404), detection stats and activity patterns; IoT staff limited to their tenant; staff routes and a service without `records:read` 403; cloud staff narrowed by `tenant_id`); C4 done (`tests/integration/test_c4_tenant_isolation.py`: dashboard summary house fence 403, Maple settings/contacts 403 and unchanged, contact by-id PATCH/DELETE 403, `/auth/me` house_ids, staff tenant routes 403; positive half for Maple owner) |
| I-7 revocation | Mohit | done (`tests/integration/test_c4_revocation.py`; S-6 60 s cache in `homeai_common`) |
| I-8 worker scale | Renuka | done (`tests/integration/test_c3_worker_scale.py`, green locally with 2 workers: 20 clips, one detection and one claim each, both workers took part, 0 failed; skips with fewer than 2 workers; not run on AWS) |
| E2E-1 test + `web/e2e/e2e-intrusion.spec.ts` | all (C4 leads the UI spec) | API test done (`tests/integration/test_e2e_intrusion.py`, green locally: alert on the owner overview 1.8 s after upload); UI spec done (`web/e2e/e2e-intrusion.spec.ts`: quiet hours + contact reorder on Settings, glass_break via API, Home Overview → ack/resolve, Ops dashboard still lists the alert) |
| Playwright `c1-feed-setup`, `c3-model-activate`, `c4-login-settings` | Ekant, Renuka, Mohit | `c1-feed-setup` done (C1-14); `c3-model-activate` done (`web/e2e/c3-model-activate.spec.ts`, green locally; needs the `eval-v1` set in the stack's S3; not part of CI); others to do (`c2-alert-lifecycle` done) |
| Accessibility pass (keyboard-only) per page | each owner | C1 pages done (focus into/out of forms, dialog focus trap, sortable headers, labelled Play); C2 pages done (focus after alert actions, false-positive dialog trap, named row controls, visible filter focus, field errors announced and focused); C3 pages done (record detail opened from a row button, focus into/out of the detail panel and Create version dialog with trap and Esc, focus kept after actions, field errors announced and focused, classify and integrity results announced, named Copy ID and Requeue; no table for the Activity chart); C4 pages done (headings refocused after actions, aria-invalid + first-error focus on settings/tenants forms, labelled icon-only buttons) |
| README: architecture, setup, demo accounts, dataset credits (ESC-50, YAMNet/AudioSet) | Mohit | done (ESC-50 via `make demo-clips` / `scripts/fetch_demo_clips.sh`, YAMNet/AudioSet attribution; local demo passwords + A-0 note that AWS uses rotated Secrets Manager / runbook value) |
| Backups: restore drill on AWS | Renuka + Mohit | done 30 Nov: on-demand `python -m app.jobs.backup` on worker → S3 `backups/2026-11-30/` (`c3_pg.dump`, per-collection mongo archives, `c3_media_events_fields.json`); artifacts downloaded and integrity-checked (`gzip -t` on mongo archives, JSON parse of media_events fields, non-empty pg dump); live Atlas not `--drop`'d (demo data). Notes in `results/b4_restore_drill.md` |

New integration tests follow the pattern in `tests/integration/` (gateway only, real tokens, restore what they
change); new Playwright specs follow `web/e2e/` (`npm run e2e`, `E2E_BASE_URL`).

## 7. Final report (D5)
- Each owner updates their D2 chapter where the build changed, from `docs/CHANGELOG.md` and their plan's
  stand-in table. C2's known list: label checked before service; room > house > tenant precedence; clip URL not
  in `GET /alerts/{id}` (browser asks C1); evaluate reachable through the gateway (token only); retries
  effectively +1/+2 min; per-copy limits replaced by S-5.
- **Design vs deployed** section (team): the table in §2.1, why Tier 3 is not built, and what adding each Tier 3
  element would change (e.g. SQS: C1/C3/C2 hand-offs become queue consumers, contracts `02` §4 change).
- **Scalability evidence** (team): `docs/RESULTS.md` tables (S-7, S-8, A-7), AWS console screenshots (ALB
  targets, ASG activity, CloudWatch dashboard), and the multi-tenancy checks (I-6).

## 8. Timeline (proposed)
| Dates | Work |
|---|---|
| Sat 21 – Tue 24 Nov | S-1…S-6 PRs; A-0 secret rotation; A-1 Terraform skeleton; A-3 ECR pipeline |
| Tue 24 – Thu 26 Nov | A-2 Atlas move; A-4/A-5/A-6 applied; S-7 scripts |
| Fri 27 – Sat 28 Nov | A-7/A-8 on AWS; measurements (S-7, S-8, I-8) into `docs/RESULTS.md`; A-10 re-runs; E2E-1 |
| Sun 29 Nov | Freeze; slides with the scalability evidence |
| Mon 30 Nov – Tue 1 Dec | Two full rehearsals on the ALB URL; fallback: single-EC2 stack + recorded video |
| Wed 2 Dec | Present (D4), with the scaled AWS layout live |
| Thu 3 – Thu 10 Dec | Final report (§7): D2 chapter updates, design vs deployed, scalability evidence; feedback fixes |
| Fri 11 Dec | Final package (D5) submitted; tear down AWS after grading |

## 9. Picking up a task (members and AI assistants)
1. Read `AGENTS.md`, this file, and the plan of the component you touch.
2. Take the next open task with your name (or *proposed* with your name, after the team sync), on a branch
   `p0/<task-id>-<topic>` or `cX/<task-id>-<topic>`.
3. Shared files (`infra/`, `libs/`, `web/src/shared`, another component): PR reviewed by that owner.
4. Record the evidence named in "Done when" (test, `docs/RESULTS.md` row, or screenshot) in the PR description.
