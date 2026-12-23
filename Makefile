.PHONY: repo-init push build-image bash shell run webapp test server prod paper

IMAGE := ghcr.io/ucmercedrobotics/gpt-mission-planner
WORKSPACE := gpt-mission-planner
# empty: $GMP_CONFIG, else ./gmp.yaml, else the packaged default config.
# A bare name (CONFIG=orchard.yaml) is one of the packaged configs.
CONFIG ?=
WEB_PORT ?= 8002
FLEET_PORT ?= 8003
MISSION_PORT ?= 12346
TARGET ?= prod
CACHE_DIR ?= ./logs/.cache
# your own config, robot schemas and context (./gmp.yaml, ./schemas, ./context),
# and the paper prompts (./experiments), mounted into the container when present
USER_MOUNTS := $(if $(wildcard gmp.yaml),-v ./gmp.yaml:/${WORKSPACE}/gmp.yaml:Z) \
	$(if $(wildcard schemas),-v ./schemas:/${WORKSPACE}/schemas:Z) \
	$(if $(wildcard context),-v ./context:/${WORKSPACE}/context:Z) \
	$(if $(wildcard experiments),-v ./experiments:/${WORKSPACE}/experiments:Z)

# set PLATFORM to linux/arm64 on silicon mac, otherwise linux/amd64
ARCH := $(shell uname -m)
PLATFORM := linux/amd64
ifneq (,$(filter $(ARCH),arm64 aarch64))
	PLATFORM := linux/arm64
endif

repo-init:
	python3 -m pip install pre-commit==3.4.0 && \
	pre-commit install && \
	git submodule update --init --recursive

push:
	docker buildx build --push \
	--platform linux/arm64,linux/amd64 \
	. -t ${IMAGE} --target ${TARGET}

build-image:
	docker build \
		--platform=$(PLATFORM) \
		. -t ${IMAGE} --target ${TARGET}

bash:
	docker run -it --rm \
		--platform=$(PLATFORM) \
		-v ./Makefile:/${WORKSPACE}/Makefile:Z \
		-v ./pyproject.toml:/${WORKSPACE}/pyproject.toml:Z \
		-v ./src/:/${WORKSPACE}/src:Z \
		-v ./scripts/:/${WORKSPACE}/scripts:Z \
		-v ./examples/:/${WORKSPACE}/examples:Z \
		-v ./logs:/${WORKSPACE}/logs:Z \
		-v ${CACHE_DIR}:/root/.cache:Z \
		-v ./test:/${WORKSPACE}/test:Z \
		${USER_MOUNTS} \
		--env-file .env \
		-p ${WEB_PORT}:8002 \
		-p ${FLEET_PORT}:8003 \
		${IMAGE} \
		bash -c "pip install -q --no-deps --no-build-isolation -e . && exec bash"

shell:
	CONTAINER_PS=$(shell docker ps -q --filter ancestor=${IMAGE}) && \
	docker exec -it $${CONTAINER_PS} bash

run:
	gmp run $(if $(CONFIG),--config $(CONFIG))

webapp:
	gmp serve $(if $(CONFIG),--config $(CONFIG)) --host 0.0.0.0 --port 8002

test:
	python -m pytest

server:
	nc -lk 172.17.0.1 12346 > test.bin

prod:
	@docker rm gpt-mission-planner >/dev/null 2>&1 || true
	docker run -d --name gpt-mission-planner \
		--platform=$(PLATFORM) \
		-v ./logs:/gpt-mission-planner/logs:Z \
		-v ${CACHE_DIR}:/root/.cache:Z \
		${USER_MOUNTS} \
		--env-file .env \
		-p ${WEB_PORT}:8002 \
		-p ${FLEET_PORT}:8003 \
		$(if $(CONFIG),-e GMP_CONFIG=$(CONFIG)) \
		${IMAGE}:latest
	@# wait for the planner, or show why it refused to start (e.g. a missing key)
	@for i in $$(seq 1 60); do \
		if docker logs gpt-mission-planner 2>&1 | grep -q "Uvicorn running"; then \
			echo "Planner running at http://localhost:${WEB_PORT}"; exit 0; fi; \
		if [ "$$(docker inspect -f '{{.State.Running}}' gpt-mission-planner)" != "true" ]; then \
			docker logs --tail 3 gpt-mission-planner; exit 1; fi; \
		sleep 1; \
	done

paper:
	docker run --rm \
		--volume ${PWD}/paper:/data \
		--user $(id -u):$(id -g) \
		--env JOURNAL=joss \
		openjournals/inara
