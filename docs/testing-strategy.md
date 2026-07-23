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

`scripts/check-api.sh` uses local Maven only when Java 17 is available. If the host `JAVA_HOME` does not point to Java 17, it runs the API tests through the Maven JDK 17 Docker image instead.
