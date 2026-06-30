# AI-GENERATED-BEGIN
# Default to a China-accessible Docker Hub mirror; override this build arg for a private registry.
ARG DOCKERHUB_LIBRARY_PREFIX=docker.m.daocloud.io/library

FROM ${DOCKERHUB_LIBRARY_PREFIX}/node:20-alpine AS build
WORKDIR /app
COPY package.json .
RUN npm install
COPY . .
RUN npm run build

FROM ${DOCKERHUB_LIBRARY_PREFIX}/nginx:stable-alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
# AI-GENERATED-END
