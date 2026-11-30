# Local or self-hosted image of the full app (the public demo is static: see verdict/site.py).
#   docker build -t verdict .
#   docker run -p 8000:8000 verdict                         # public-demo mode: sandbox + retrievers, no paid API
#   docker run -p 8000:8000 -e ANTHROPIC_API_KEY=... verdict  # also enables the Claude pipeline tabs
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY verdict ./verdict
COPY data ./data
COPY eval ./eval

# Bake all three models (embedding, reranker, NLI) and the index into the image, so a
# cold start never downloads anything: the page is served within seconds and the
# models finish loading in the background (see verdict/boot.py).
RUN python -m verdict warmup

# Run as an unprivileged user.
RUN useradd --create-home --uid 1000 verdict && chown -R verdict /app
USER verdict

EXPOSE 8000
CMD ["python", "-m", "verdict", "serve", "--host", "0.0.0.0", "--port", "8000"]
