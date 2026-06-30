#!/usr/bin/env bash
set -euo pipefail
BASE_DIR="/opt/agentflow"
BACKUP_DIR="$BASE_DIR/backups/$(date +%Y%m%d_%H%M%S)"
mkdir -p "$BACKUP_DIR"
docker exec agentflow-postgres pg_dump -U "${POSTGRES_USER:-agentflow}" "${POSTGRES_DB:-agentflow}" > "$BACKUP_DIR/agentflow.sql"
if [ -d "$BASE_DIR/deploy/data/minio" ]; then tar -czf "$BACKUP_DIR/minio.tar.gz" "$BASE_DIR/deploy/data/minio"; fi
if [ -f "$BASE_DIR/.env" ]; then cp "$BASE_DIR/.env" "$BACKUP_DIR/.env.backup"; fi
echo "Backup completed: $BACKUP_DIR"
