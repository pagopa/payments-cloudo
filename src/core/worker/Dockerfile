# syntax=docker/dockerfile:1@sha256:572cebbc2b15e6f84c077742952674889cb63cd5e9b80abdffcbe587b6f19183

FROM python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0 AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

ARG APP_PATH=.

RUN apt-get update && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY ${APP_PATH}/requirements.txt /tmp/requirements.txt
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --upgrade pip && \
    pip install -r /tmp/requirements.txt


FROM python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/home/site/wwwroot \
    API_PREFIX=/api \
    PATH="/opt/venv/bin:$PATH"

ARG TERRAFORM_VERSION=1.14.8

# az CLI comes from requirements.txt (pip): the MS apt repo for azure-cli
# lags behind Debian's codenames. Copied early so `az aks install-cli` below can use it.
COPY --from=builder /opt/venv /opt/venv

RUN apt-get update && apt-get upgrade -y && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        tzdata \
        ca-certificates \
        curl \
        jq \
        git \
        postgresql-client \
        wget \
    && curl -LO "https://dl.k8s.io/release/$(curl -L -s https://dl.k8s.io/release/stable.txt)/bin/linux/amd64/kubectl" \
    && install -o root -g root -m 0755 kubectl /usr/local/bin/kubectl \
    && rm kubectl \
    && az aks install-cli \
    && rm -rf /var/lib/apt/lists/*

# Terraform binary (kept in its own layer: a version bump here doesn't
# invalidate the az/kubectl layer above). unzip is only needed transiently.
RUN apt-get update && apt-get install -y --no-install-recommends unzip \
    && curl -fsSL https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}/terraform_${TERRAFORM_VERSION}_linux_amd64.zip -o /tmp/terraform.zip \
    && unzip /tmp/terraform.zip -d /usr/local/bin \
    && rm -rf /tmp/terraform.zip \
    && apt-get purge -y --auto-remove unzip \
    && rm -rf /var/lib/apt/lists/* \
    && terraform version

ARG APP_PATH=.
COPY ${APP_PATH}/ /home/site/wwwroot/

WORKDIR /home/site/wwwroot

# Run state is shared via Table Storage: set WEB_CONCURRENCY to add processes
# (each one also runs FASTAPI_QUEUE_CONCURRENCY runbooks in parallel).
CMD ["python", "-m", "uvicorn", "--app-dir", "/home/site/wwwroot", "fastapi_app:app", "--host", "0.0.0.0", "--port", "80", "--no-access-log"]
