FROM python:3.12-slim

# nautilus_trader publishes manylinux wheels, so this doesn't need a
# Rust/C build toolchain — just enough to satisfy any transitive
# dependency that only ships an sdist (chromadb/sentence-transformers
# chain occasionally does).
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# pyproject.toml has no explicit package list (setuptools auto-discovers
# from the source tree), so the dependency install can't be split into
# its own cached layer ahead of the source copy the way a requirements.txt
# based image normally would.
COPY . .
RUN pip install --no-cache-dir ".[dev]"

ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app

CMD ["bash"]
