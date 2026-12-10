FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 VRITAN_HOSTED=1 \
    OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 OPENCV_FOR_THREADS_NUM=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates libglib2.0-0 poppler-utils \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 vritan && useradd --uid 10001 --gid 10001 --no-create-home vritan

WORKDIR /app
COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/*.py ./
COPY backend/dependencies ./dependencies
COPY backend/repositories ./repositories
COPY backend/routers ./routers
COPY backend/schemas ./schemas
COPY backend/services ./services
COPY backend/utils ./utils
COPY backend/migrations ./migrations

USER vritan
CMD ["python", "serve.py"]
