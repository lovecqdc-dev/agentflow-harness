# Default to a China-accessible Docker Hub mirror; override this build arg for a private registry.
ARG DOCKERHUB_LIBRARY_PREFIX=docker.m.daocloud.io/library
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

FROM ${DOCKERHUB_LIBRARY_PREFIX}/python:3.11-slim
# Re-declare this pre-FROM build argument because Docker scopes it separately inside the build stage.
ARG PIP_INDEX_URL
WORKDIR /app
COPY requirements.txt .
# Package downloads can be slow on self-hosted servers, so use a configurable reachable mirror and keep retries explicit.
RUN pip install --no-cache-dir --default-timeout=120 --retries=5 --index-url ${PIP_INDEX_URL} -r requirements.txt
COPY app ./app
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
