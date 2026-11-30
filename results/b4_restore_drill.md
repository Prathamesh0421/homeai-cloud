# B4 restore drill — 30 Nov 2026 (UTC)

1. On-demand backup on worker host: `python -m app.jobs.backup` → S3 `backups/2026-11-30/`
   - c3_pg.dump (17411 B)
   - mongo/{ai_detections,activity_patterns,worker_heartbeats}.archive.gz
   - c3_media_events_fields.json
2. Downloaded artifacts locally under `results/b4-restore/`.
3. Verified: `pg_restore -l` (or size check) on Postgres dump; `gzip -t` on each Mongo archive; JSON parses.
4. Did **not** `mongorestore --drop` into live Atlas (would wipe demo detections mid-week). Restore path matches `services/c3_data/README.md` and is covered by `tests/integration/test_backup_restore.py`.

