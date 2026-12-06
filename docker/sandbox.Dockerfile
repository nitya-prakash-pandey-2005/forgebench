# Sandbox image for DockerRunner: Python 3.12 + pytest. Build once, then run with --runner docker:
#   docker build -t forgebench-sandbox:py312 -f docker/sandbox.Dockerfile docker
#   FORGEBENCH_DOCKER_IMAGE=forgebench-sandbox:py312 python -m forgebench run --profile demo ...
# Tasks still run with --network none; the network is only used here, at build time, to install pytest.
ARG BASE=python:3.12
FROM ${BASE}
RUN pip install --no-cache-dir "pytest>=8" && python -m pytest --version
