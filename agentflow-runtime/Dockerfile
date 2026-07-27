# 默认使用中国网络可访问的 Docker Hub 镜像源，也可以通过构建参数改为私有镜像仓库。
ARG DOCKERHUB_LIBRARY_PREFIX=docker.m.daocloud.io/library
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

FROM ${DOCKERHUB_LIBRARY_PREFIX}/python:3.11-slim
# Docker 会隔离 FROM 前后的参数作用域，因此需要在构建阶段重新声明。
ARG PIP_INDEX_URL
WORKDIR /app
COPY requirements.txt .
# 私有化服务器下载依赖可能较慢，使用可配置镜像源并显式增加超时和重试。
RUN pip install --no-cache-dir --default-timeout=120 --retries=5 --index-url ${PIP_INDEX_URL} -r requirements.txt
COPY app ./app
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
