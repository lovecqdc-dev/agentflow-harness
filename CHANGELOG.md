# CHANGELOG.md

## 0.1.0 - Initial Skeleton

### Changed

- Docker deployment now defaults to configurable China-accessible image mirror prefixes for base images and Compose service images.
- `agentflow-api` Docker builds now use a Maven mirror configuration and verbose Maven output for easier server-side troubleshooting.
- `agentflow-api` Maven compilation now targets Java 17 so Java record types compile correctly.

### Added

- Monorepo project structure.
- Codex development governance docs.
- Docker Compose deployment.
- PostgreSQL + pgvector, Redis, MinIO, Nginx services.
- Spring Boot API skeleton.
- FastAPI Runtime skeleton.
- Vue3 Web skeleton.
- Initial database schema.
- Deployment scripts.
- Check scripts.
