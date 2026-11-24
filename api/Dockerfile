# RouteWise API and worker. Build from the repo root (the image includes ../optimizer):
#   docker build -f api/Dockerfile -t routewise-api .
FROM python:3.12-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_DEFAULT_TIMEOUT=120
RUN python -m venv /venv
ENV PATH=/venv/bin:$PATH
WORKDIR /src
# The solver library (OR-Tools) first: it changes least often.
COPY optimizer/pyproject.toml optimizer/pyproject.toml
COPY optimizer/routewise_optimizer optimizer/routewise_optimizer
RUN pip install ./optimizer
# The API's dependencies next, so code changes don't reinstall them.
COPY api/pyproject.toml api/pyproject.toml
RUN mkdir api/app && touch api/app/__init__.py && pip install ./api && pip uninstall -y routewise-api
COPY api/app api/app
RUN rm -rf api/build api/*.egg-info && pip install --no-deps ./api

FROM python:3.12-slim
ENV PATH=/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# The commit in /health and the startup lines (app.build_info): the image has no git.
#   docker build --build-arg GIT_COMMIT=$(git rev-parse --short=7 HEAD) ...
ARG GIT_COMMIT=unknown
ENV GIT_COMMIT=$GIT_COMMIT
# Optional: --build-arg GIT_COMMIT_TIME=$(git log -1 --format=%cI)
ARG GIT_COMMIT_TIME=
ENV GIT_COMMIT_TIME=$GIT_COMMIT_TIME
RUN useradd --system --uid 10001 --no-create-home routewise
COPY --from=build /venv /venv
WORKDIR /srv
# Migrations ship with the image: `docker run ... alembic upgrade head` (used on deploy, #20).
COPY api/alembic.ini ./
COPY api/migrations ./migrations
# Pincode centroids (GeoNames, CC BY 4.0): `python -m app.cli load-pincodes`.
COPY api/data ./data
USER routewise
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"]
# The app writes its own access log (app.middleware) and configures logging (app.log).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
