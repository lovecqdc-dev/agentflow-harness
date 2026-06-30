#!/usr/bin/env bash
set -euo pipefail
sudo mkdir -p /opt/agentflow
sudo mkdir -p /opt/agentflow/backups
sudo mkdir -p /opt/agentflow/deploy/data/{postgres,redis,minio,logs}
echo "Server directories initialized under /opt/agentflow"
