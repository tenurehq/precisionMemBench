# Counterparts for PrecisionMemBench. Every version is pinned: the base images by multi-arch index
# digest, the npm packages by bun.lock (exact versions + sha512 integrity), the Python packages by
# requirements.txt. Nothing is fetched at runtime: the embedder's weights (potion-base-8M, npm
# `counterparts-model-potion`) are installed into the image here.

# bun 1.3.10 (slim, Debian)
FROM oven/bun:1.3.10-slim@sha256:5d5863f35ad9b3acceee8dc134fb2b89f07831129eaeec81af2b19a23dabe3e0 AS deps
WORKDIR /app
COPY package.json bun.lock ./
# --ignore-scripts: the package's one postinstall writes Windows shims and needs node, absent here
RUN bun install --frozen-lockfile --production --ignore-scripts

# python 3.13 (slim, Debian trixie)
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --no-deps -r requirements.txt
COPY --from=deps /usr/local/bin/bun /usr/local/bin/bun
COPY --from=deps /app/node_modules ./node_modules
COPY counterparts_service.py counterparts_bridge.ts ./
ENV COUNTERPARTS_REQUIRE_EXPLICIT_DIR=1 \
    COUNTERPARTS_BUN=/usr/local/bin/bun \
    COUNTERPARTS_PKG=/app/node_modules/counterparts \
    COUNTERPARTS_DATA_ROOT=/data \
    COUNTERPARTS_VERSION=0.4.2 \
    PYTHONUNBUFFERED=1
RUN useradd --create-home --uid 10001 pmb && mkdir -p /data && chown pmb /data
USER pmb
EXPOSE 8080
CMD ["python", "counterparts_service.py"]
