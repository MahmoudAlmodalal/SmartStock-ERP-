FROM python:3.15.2-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PATH="/app/.venv/bin:$PATH"
RUN pip install --no-cache-dir uv==0.13.10
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-install-project --python /usr/local/bin/python
COPY . .
CMD ["gunicorn", "--reload", "--bind", "unix:/run/smartstock/backend.sock", "config.wsgi:application"]
