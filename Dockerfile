ARG PYTHON_IMAGE=python:3.11-bookworm
ARG SPOT_VERSION=2.13.1
ARG SPIN_VERSION=6.5.2

FROM ${PYTHON_IMAGE} AS builder

# Install only the dependencies declared in pyproject.toml, so this layer is
# reused when just the source changes: build a stub package, install it with
# its dependencies, then remove the stub.
WORKDIR /build
COPY pyproject.toml README.md LICENSE ./
RUN mkdir -p src/gpt_mission_planner && touch src/gpt_mission_planner/__init__.py && \
  python -m pip install --upgrade pip "setuptools>=77" && \
  python -m pip install ".[speech,dev]" && \
  python -m pip uninstall -y gpt-mission-planner

FROM ${PYTHON_IMAGE} AS base

ARG SPOT_VERSION
ARG SPIN_VERSION

ENV MAKEFLAGS=-j4

RUN apt update && apt install -y byacc flex graphviz

RUN set -e; \
  echo "Building SPIN from source..."; \
  curl -Lo- https://github.com/nimble-code/Spin/archive/refs/tags/version-${SPIN_VERSION}.tar.gz | \
  tar -xzf-; make -C Spin-version-${SPIN_VERSION}/Src; \
  install -m 0755 Spin-version-${SPIN_VERSION}/Src/spin /usr/local/bin/spin; \
  rm -rf Spin-version-${SPIN_VERSION}; spin -V; \
  echo "Building SPOT from source..."; \
  curl -Lo- https://www.lrde.epita.fr/dload/spot/spot-${SPOT_VERSION}.tar.gz | \
  tar -xzf-; cd spot-${SPOT_VERSION}; ./configure; make; make install

RUN apt -y update && DEBIAN_FRONTEND=noninteractive apt install -y \
  software-properties-common build-essential wget netcat-openbsd vim ffmpeg

COPY --from=builder /usr/local /usr/local

# SPOT's Python bindings are installed into the python3 folder, not python3.11
ENV PYTHONPATH="/usr/lib/python3/dist-packages"

WORKDIR /gpt-mission-planner

FROM base AS prod

COPY ./Makefile ./pyproject.toml ./README.md ./LICENSE /gpt-mission-planner/
COPY ./src /gpt-mission-planner/src
RUN python -m pip install --no-deps --no-build-isolation /gpt-mission-planner

EXPOSE 8002
# Fleet discovery: robots register and heartbeat here.
EXPOSE 8003

CMD ["gmp", "serve", "--host", "0.0.0.0", "--port", "8002"]
