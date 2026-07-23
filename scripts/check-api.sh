#!/usr/bin/env bash
# Prefer local Maven only when Java 17 is available; otherwise use the pinned Maven JDK 17 container.
set -euo pipefail
API_DIR="$(cd "$(dirname "$0")/../agentflow-api" && pwd)"
DOCKERHUB_LIBRARY_PREFIX="${DOCKERHUB_LIBRARY_PREFIX:-docker.m.daocloud.io/library}"
MAVEN_IMAGE="${MAVEN_IMAGE:-${DOCKERHUB_LIBRARY_PREFIX}/maven:3.9.9-eclipse-temurin-17}"

java_major_version() {
  if ! command -v java >/dev/null 2>&1; then
    return 1
  fi

  local version_line version
  version_line="$(java -version 2>&1 | head -n 1)"
  version="$(printf '%s' "$version_line" | sed -E 's/.*version "([^"]+)".*/\1/')"

  if [[ "$version" == 1.* ]]; then
    printf '%s\n' "$version" | cut -d. -f2
  else
    printf '%s\n' "$version" | cut -d. -f1
  fi
}

docker_run_api_tests() {
  local docker_cmd api_mount
  api_mount="$API_DIR"

  if command -v docker.exe >/dev/null 2>&1 && docker.exe version >/dev/null 2>&1; then
    docker_cmd="docker.exe"
    if command -v wslpath >/dev/null 2>&1 && [[ "$API_DIR" == /mnt/* ]]; then
      api_mount="$(wslpath -w "$API_DIR")"
    fi
  elif command -v docker >/dev/null 2>&1 && docker version >/dev/null 2>&1; then
    docker_cmd="docker"
  else
    echo "Java 17 is not available locally, and Docker is not available for the Maven JDK 17 fallback." >&2
    echo "Install Java 17, set JAVA_HOME to Java 17, or enable Docker Desktop/WSL Docker access." >&2
    return 1
  fi

  "$docker_cmd" run --rm -v "$api_mount:/app" -w /app "$MAVEN_IMAGE" mvn -s docker/maven-settings.xml test
}

if command -v mvn >/dev/null 2>&1 && JAVA_MAJOR="$(java_major_version)" && [ "$JAVA_MAJOR" -ge 17 ]; then
  cd "$API_DIR"
  mvn -s docker/maven-settings.xml test
else
  docker_run_api_tests
fi
