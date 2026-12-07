# Official BookForge Container Image
# Bundles Python 3.12, uv, Typst (via typst Python wheel), Noto CJK + DejaVu fonts, and Poppler.

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_SYSTEM_PYTHON=1 \
    BOOKFORGE_WORKSPACE=/workspace

# Install Noto CJK fonts, DejaVu fallback fonts, Poppler, and fontconfig
RUN apt-get update && apt-get install -y --no-install-recommends \
        fontconfig \
        fonts-noto-cjk \
        fonts-noto-cjk-extra \
        fonts-dejavu-core \
        poppler-utils \
        ca-certificates \
    && fc-cache -fv \
    && rm -rf /var/lib/apt/lists/*

# Install uv for fast deterministic installs
RUN pip install --no-cache-dir uv

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src

# Install BookForge CLI and MCP Server globally in the container
RUN uv pip install --system .

WORKDIR /workspace
VOLUME ["/workspace"]

# Default entrypoint runs CLI; override with `bookforge-mcp` for stdio MCP transport
ENTRYPOINT ["bookforge"]
CMD ["--help"]
