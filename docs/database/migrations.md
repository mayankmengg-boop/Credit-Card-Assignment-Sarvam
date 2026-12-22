# Migrations

- Tool: **Alembic** (`backend/migrations/`), written by hand. No autogenerate in CI. Autogenerate may be used locally as a starting point only.
- The backend container entrypoint runs `alembic upgrade head` and then the idempotent seed loader before starting uvicorn.
- Naming: `NNNN_short_description.py` with sequential revision IDs (`0001`, `0002`, …), so the order reads at a glance.
- Every migration has a working `downgrade()`.
- The **baseline `0001_baseline`** creates the `vector` extension and **the full approved schema** ([schema.dbml](schema.dbml)), even for tables used only by later slices. The contract is approved, and a single baseline avoids churn.
- Changes after the baseline:
  1. Update `schema.dbml` and `data-model.md` in the same PR.
  2. Make additive changes first (nullable column or new table). Backfill. Then tighten constraints in a later migration.
  3. Integration tests run against a database upgraded from zero, so migrations are tested on every run.

## Commands

```bash
docker compose exec backend alembic upgrade head
docker compose exec backend alembic downgrade -1
docker compose exec backend alembic revision -m "add x"   # then edit by hand
```
