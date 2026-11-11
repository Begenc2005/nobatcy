# Engine for a Linux server (CPU). For NVIDIA cards use Dockerfile.nvidia.
FROM node:20-slim AS console
WORKDIR /src
COPY console/package.json console/package-lock.json ./
RUN npm ci
COPY console/ ./
RUN npm run build

FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY engine/ ./engine/
RUN pip install --no-cache-dir "./engine[cpu]"
COPY --from=console /src/dist ./ui
ENV FR_DATA_DIR=/data FR_MODELS_DIR=/models FR_HOST=0.0.0.0 FR_PORT=8750
VOLUME ["/data", "/models"]
EXPOSE 8750
CMD ["fr-engine", "serve", "--ui", "/app/ui"]
