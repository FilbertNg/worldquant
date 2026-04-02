FROM python:3.12-slim

# Install uv (fast Python dependency manager – per implementation plan §1)
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app

# Copy dependency manifest first for Docker layer caching
COPY pyproject.toml uv.lock ./

# Install dependencies via uv
RUN uv sync --no-dev --no-install-project

COPY . /app

# CMD ["uv", "run", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]
CMD ["uv", "run", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
