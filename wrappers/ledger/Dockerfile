# Ledger (agents-memory-ledger) for PrecisionMemBench: the provider at a pinned public commit, its models pinned by
# revision, CPU PyTorch. The wrapper is ledger_service.py next to this file; it only adapts /add, /search, /reset, /wait.
FROM python:3.13-slim@sha256:9d2e5553305c7c7b0097999bb17187c69b921ccd6bc9d40e4bb5ebe652c00285

ARG LEDGER_COMMIT=5a3aa0b51cfe0a2fa2fdbcb9259739e258d7422e
ARG HF_ENDPOINT=https://huggingface.co

RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN git clone https://github.com/liwangcc/agents-memory-ledger.git /ledger \
    && git -C /ledger checkout --detach "$LEDGER_COMMIT"
RUN pip install --no-cache-dir torch==2.11.0 --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir numpy==2.2.6 snowballstemmer==3.1.1 transformers==5.8.1 safetensors==0.7.0 \
       tokenizers==0.22.2 sentence-transformers==5.5.0 huggingface_hub==1.15.0 \
    && pip install --no-cache-dir --no-deps /ledger
RUN HF_ENDPOINT="$HF_ENDPOINT" python -c "from huggingface_hub import snapshot_download; snapshot_download('BAAI/bge-m3', revision='5617a9f61b028005a4858fdac845db406aefb181', local_dir='/models/bge-m3', ignore_patterns=['onnx/*', 'imgs/*']); snapshot_download('Qwen/Qwen3-Reranker-0.6B', revision='e61197ed45024b0ed8a2d74b80b4d909f1255473', local_dir='/models/Qwen3-Reranker-0.6B')"

COPY ledger_service.py /app/ledger_service.py
# models/recall-lora (the bundled recall adapter) is read relative to the checkout
WORKDIR /ledger
ENV PYTHONPATH=/ledger/benchmarks \
    HF_HUB_OFFLINE=1 \
    LEDGER_PMB_MODE=ledger \
    LEDGER_PMB_MODELS=/models \
    LEDGER_PMB_PYTHON=/usr/local/bin/python \
    LEDGER_PMB_ROOT=/tmp/ledger-stores \
    LEDGER_PMB_HOST=0.0.0.0 \
    LEDGER_PMB_PORT=8080 \
    LEDGER_PMB_WAIT_MS=7000 \
    LEDGER_PMB_SOURCE=person
EXPOSE 8080
CMD ["python", "-u", "/app/ledger_service.py"]
