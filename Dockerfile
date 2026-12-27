FROM python:3.14-slim-trixie@sha256:03d49e06b761277805c529646a538515c22d7b1e2240fc62b704b0e027a2ae2e
COPY requirements.txt /tmp/
RUN pip install --no-cache-dir --only-binary=:all: --require-hashes -r /tmp/requirements.txt && pip check
WORKDIR /app
# hs-embed-1 places a question near the passages that answer it, in a hundred languages. MIT licence, 186 MB, no graphics card.
ARG MODEL=https://huggingface.co/hindsight-ai/hs-embed-1/resolve/241c31fa81801ed1fedc5370a008b89d8ccba025
ADD --chmod=a+rX --checksum=sha256:ad880bb19889113774d139ca02c20d4eeda936ebefb3e0d647492b20968ce432 $MODEL/onnx/model.onnx model/
ADD --chmod=a+rX --checksum=sha256:f34b44a6dc8a0eef651bfa10e8325057530152606a69d9c3b6ae02efb1558f0a $MODEL/tokenizer.json model/
# Mermaid draws the diagrams, in the browser. MIT licence.
ADD --chmod=a+rX --checksum=sha256:b600fd4cc8927eb4f8f0b2883bfcd864d3575a983d07a44e243c949bdd3ea27f \
    https://cdn.jsdelivr.net/npm/@mermaid-js/tiny@12.4.1/dist/mermaid.tiny.js mermaid.js
# The checker and the registry of aeion-framework, unchanged, at the version compose.yaml names.
COPY --from=framework AxiomSpec AxiomSpec
COPY --from=framework server/axiom_service server/axiom_service
COPY --chmod=a+rX aeion_core aeion_core
COPY --chmod=a+rX knowledge own/aeion-core
ENV PYTHONPATH=/app:/app/server PYTHONDONTWRITEBYTECODE=1 PYTHONWARNINGS=ignore
USER 10001:10001
CMD ["python", "-m", "aeion_core.app"]
