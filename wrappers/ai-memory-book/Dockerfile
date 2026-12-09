FROM --platform=linux/amd64 python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    MEMORY_BOOK_TEXT_BACKEND=python \
    PYTHONPATH=/opt/ai-memory-book/src

WORKDIR /opt/wrapper
COPY requirements.lock dependency-lock.json source-manifest.json fetch_source.py ./
RUN python fetch_source.py /opt/ai-memory-book \
    && python -m pip install --no-cache-dir --only-binary=:all: --require-hashes --no-deps -r requirements.lock \
    && python -m pip check

COPY ai_memory_book_service.py ./
RUN python -c 'import hashlib; from pathlib import Path; assert hashlib.sha256(Path("ai_memory_book_service.py").read_bytes()).hexdigest() == "667ad0851a83196578e62fad3de80da071565f6c49834a73b97995cd7f217307"' \
    && python -c 'from memory_book import MemoryBook; from memory_book._text_backend import BACKEND_NAME; assert BACKEND_NAME == "python"; from ai_memory_book_service import PrecisionMemStore; s = PrecisionMemStore(); s.close()' \
    && python fetch_source.py /opt/ai-memory-book --verify-only

USER 65532:65532
EXPOSE 8080
CMD ["python", "ai_memory_book_service.py"]
