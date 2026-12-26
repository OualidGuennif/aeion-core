# syntax=docker/dockerfile:1
FROM python:3.15.3-slim-trixie@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d
COPY requirements.txt /tmp/
RUN pip install --no-cache-dir --only-binary=:all: --require-hashes -r /tmp/requirements.txt && pip check
WORKDIR /app
# The checker, the questions and the diagrams of aeion-framework, at the version compose.yaml names.
COPY --from=framework AxiomSpec AxiomSpec
COPY aeion_docs aeion_docs
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONWARNINGS=ignore
USER 10001
CMD ["python", "-m", "aeion_docs.app"]
