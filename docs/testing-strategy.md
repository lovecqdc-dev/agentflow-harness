# Testing Strategy

## Required Checks

- API unit tests.
- Runtime unit tests.
- Frontend build.
- Docker Compose smoke test.
- Database init script check.
- Status transition tests.
- Tool Contract schema validation tests.

## Scripts

```bash
bash scripts/check-api.sh
bash scripts/check-runtime.sh
bash scripts/check-web.sh
bash scripts/check-all.sh
```
