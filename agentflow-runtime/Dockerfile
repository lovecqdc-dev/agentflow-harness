# Default to a China-accessible Docker Hub mirror; override this build arg for a private registry.
ARG DOCKERHUB_LIBRARY_PREFIX=docker.m.daocloud.io/library

FROM ${DOCKERHUB_LIBRARY_PREFIX}/python:3.11-slim
WORKDIR /app
COPY requirements.txt .
# Package downloads can be slow on self-hosted servers, so keep installation resilient without changing dependencies.
RUN pip install --no-cache-dir --default-timeout=120 --retries=5 -r requirements.txt
COPY app ./app
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
