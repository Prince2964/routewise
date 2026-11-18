# RouteWise API. Build from api/:  docker build -t routewise-api .
FROM python:3.12-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /venv
ENV PATH=/venv/bin:$PATH
WORKDIR /src
# Dependencies first, so code changes don't reinstall them.
COPY pyproject.toml ./
RUN mkdir app && touch app/__init__.py && pip install . && pip uninstall -y routewise-api
COPY app ./app
RUN rm -rf build *.egg-info && pip install --no-deps .

FROM python:3.12-slim
ENV PATH=/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN useradd --system --uid 10001 --no-create-home routewise
COPY --from=build /venv /venv
WORKDIR /srv
# Migrations ship with the image: `docker run ... alembic upgrade head` (used on deploy, #20).
COPY alembic.ini ./
COPY migrations ./migrations
# Pincode centroids (GeoNames, CC BY 4.0): `python -m app.cli load-pincodes`.
COPY data ./data
USER routewise
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)"]
# The app writes its own access log (app.middleware) and configures logging (app.log).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
