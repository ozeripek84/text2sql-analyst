FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv
RUN useradd --create-home app
USER app
WORKDIR /home/app/text2sql
COPY --chown=app pyproject.toml uv.lock README.md ./
COPY --chown=app src src
RUN uv sync --frozen --no-dev
COPY --chown=app knowledge knowledge
COPY --chown=app app.py ./
EXPOSE 8501
# Pass DATABASE_URL (a loaded PostgreSQL) and ANTHROPIC_API_KEY or OPENAI_BASE_URL at run time.
CMD ["uv", "run", "--no-dev", "streamlit", "run", "app.py", "--server.address=0.0.0.0"]
