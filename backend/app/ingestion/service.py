"""SHA-256 idempotent document ingestion, listing, deletion, and seed loading."""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

import asyncpg
import structlog
from pgvector import HalfVector

from app.ingestion.chunker import chunk_document
from app.ingestion.parser import parse_document
from app.retrieval.embedder import EmbedderService

logger = structlog.get_logger(__name__)

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._\-\u0900-\u097F\u0980-\u09FF]+")


def get_uploads_dir() -> Path:
    """Return persistent directory for uploaded PDF/TXT files."""
    base = os.environ.get("PRAMANA_UPLOADS_DIR", "/app/data/uploads")
    path = Path(base)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _sanitize_disk_name(filename: str) -> str:
    safe = _SAFE_FILENAME_RE.sub("_", Path(filename).name).strip("._")
    return safe or "document.txt"


def _persist_uploaded_file(doc_id: uuid.UUID | str, filename: str, raw_bytes: bytes) -> Path:
    """Persist original PDF/TXT bytes to data/uploads/{doc_id}_{sanitized_filename}."""
    uploads = get_uploads_dir()
    target = uploads / f"{doc_id}_{_sanitize_disk_name(filename)}"
    target.write_bytes(raw_bytes)
    return target


@dataclass(slots=True)
class IngestedDocumentResult:
    """Result returned for each uploaded or seeded document."""

    id: str
    filename: str
    file_hash: str
    file_type: str
    page_count: int
    language: str
    status: str
    chunk_count: int
    corpus_version: int
    deduplicated: bool


async def ingest_document(
    pool: asyncpg.Pool,
    embedder: EmbedderService,
    filename: str,
    raw_bytes: bytes,
) -> IngestedDocumentResult:
    """Ingest a PDF or TXT document idempotently with atomic corpus_version bump."""
    if not raw_bytes:
        raise ValueError(f"Uploaded file '{filename}' is empty.")

    safe_name = Path(filename).name
    file_hash = hashlib.sha256(raw_bytes).hexdigest()

    async with pool.acquire() as conn:
        existing = await conn.fetchrow(
            """
            SELECT d.id, d.filename, d.file_hash, d.file_type, d.page_count,
                   d.language, d.status,
                   (SELECT COUNT(*) FROM chunks c WHERE c.document_id = d.id) AS chunk_count,
                   (SELECT corpus_version FROM corpus_state WHERE id = 1) AS corpus_version
            FROM documents d
            WHERE d.file_hash = $1
            """,
            file_hash,
        )
        if existing is not None:
            _persist_uploaded_file(existing["id"], existing["filename"], raw_bytes)
            logger.info(
                "document_ingest_deduplicated",
                filename=safe_name,
                file_hash=file_hash[:12],
                document_id=str(existing["id"]),
            )
            return IngestedDocumentResult(
                id=str(existing["id"]),
                filename=existing["filename"],
                file_hash=existing["file_hash"],
                file_type=existing["file_type"],
                page_count=int(existing["page_count"]),
                language=existing["language"],
                status=existing["status"],
                chunk_count=int(existing["chunk_count"]),
                corpus_version=int(existing["corpus_version"] or 1),
                deduplicated=True,
            )

    parsed = await parse_document(safe_name, raw_bytes)
    chunks = chunk_document(parsed)
    if not chunks:
        raise ValueError(f"No extractable text found in '{safe_name}'.")

    # Vectorized CPU batch ingestion (batch_size=64) keeps 300+ page PDFs responsive
    vectors = await embedder.embed_passages(
        [c.contextual_content for c in chunks], batch_size=64
    )
    doc_id = uuid.uuid4()
    _persist_uploaded_file(doc_id, safe_name, raw_bytes)

    async with pool.acquire() as conn:
        async with conn.transaction():
            inserted = await conn.fetchrow(
                """
                INSERT INTO documents (id, filename, file_hash, file_type, page_count, language, status)
                VALUES ($1, $2, $3, $4, $5, $6, 'indexed')
                ON CONFLICT (file_hash) DO NOTHING
                RETURNING id
                """,
                doc_id,
                safe_name,
                file_hash,
                parsed.file_type,
                parsed.page_count,
                parsed.language,
            )

            if inserted is None:
                # Concurrent identical upload committed first
                existing = await conn.fetchrow(
                    """
                    SELECT d.id, d.filename, d.file_hash, d.file_type, d.page_count,
                           d.language, d.status,
                           (SELECT COUNT(*) FROM chunks c WHERE c.document_id = d.id) AS chunk_count,
                           (SELECT corpus_version FROM corpus_state WHERE id = 1) AS corpus_version
                    FROM documents d
                    WHERE d.file_hash = $1
                    """,
                    file_hash,
                )
                return IngestedDocumentResult(
                    id=str(existing["id"]),
                    filename=existing["filename"],
                    file_hash=existing["file_hash"],
                    file_type=existing["file_type"],
                    page_count=int(existing["page_count"]),
                    language=existing["language"],
                    status=existing["status"],
                    chunk_count=int(existing["chunk_count"]),
                    corpus_version=int(existing["corpus_version"] or 1),
                    deduplicated=True,
                )

            chunk_rows = [
                (
                    uuid.uuid4(),
                    doc_id,
                    safe_name,
                    chunk.page_number,
                    chunk.section_title,
                    chunk.chunk_index,
                    chunk.content,
                    chunk.contextual_content,
                    HalfVector(vec),
                    chunk.token_count,
                )
                for chunk, vec in zip(chunks, vectors, strict=True)
            ]

            insert_sql = """
                INSERT INTO chunks (
                    id, document_id, doc_name, page_number, section_title,
                    chunk_index, content, contextual_content, embedding, token_count
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
            """
            for start in range(0, len(chunk_rows), 500):
                await conn.executemany(insert_sql, chunk_rows[start : start + 500])

            corpus_version = await conn.fetchval(
                """
                UPDATE corpus_state
                SET corpus_version = corpus_version + 1, updated_at = NOW()
                WHERE id = 1
                RETURNING corpus_version
                """
            )

    logger.info(
        "document_ingested",
        document_id=str(doc_id),
        filename=safe_name,
        language=parsed.language,
        pages=parsed.page_count,
        chunks=len(chunks),
        corpus_version=int(corpus_version),
    )
    return IngestedDocumentResult(
        id=str(doc_id),
        filename=safe_name,
        file_hash=file_hash,
        file_type=parsed.file_type,
        page_count=parsed.page_count,
        language=parsed.language,
        status="indexed",
        chunk_count=len(chunks),
        corpus_version=int(corpus_version),
        deduplicated=False,
    )


async def list_documents(pool: asyncpg.Pool) -> tuple[list[dict], int]:
    """List indexed documents with chunk counts and active corpus_version."""
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT d.id, d.filename, d.file_hash, d.file_type, d.page_count,
                   d.language, d.status, d.created_at,
                   COUNT(c.id) AS chunk_count
            FROM documents d
            LEFT JOIN chunks c ON c.document_id = d.id
            GROUP BY d.id
            ORDER BY d.created_at DESC, d.filename ASC
            """
        )
        corpus_version = await conn.fetchval(
            "SELECT corpus_version FROM corpus_state WHERE id = 1"
        )

    docs = [
        {
            "id": str(r["id"]),
            "filename": r["filename"],
            "file_hash": r["file_hash"],
            "file_type": r["file_type"],
            "page_count": int(r["page_count"]),
            "language": r["language"],
            "status": r["status"],
            "chunk_count": int(r["chunk_count"]),
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        }
        for r in rows
    ]
    return docs, int(corpus_version or 1)


async def delete_document(pool: asyncpg.Pool, document_id: str) -> tuple[bool, int]:
    """Delete a document and atomically bump corpus_version to invalidate stale cache."""
    doc_uuid = uuid.UUID(document_id)
    async with pool.acquire() as conn:
        async with conn.transaction():
            deleted = await conn.fetchval(
                "DELETE FROM documents WHERE id = $1 RETURNING id",
                doc_uuid,
            )
            if deleted is None:
                version = await conn.fetchval(
                    "SELECT corpus_version FROM corpus_state WHERE id = 1"
                )
                return False, int(version or 1)

            corpus_version = await conn.fetchval(
                """
                UPDATE corpus_state
                SET corpus_version = corpus_version + 1, updated_at = NOW()
                WHERE id = 1
                RETURNING corpus_version
                """
            )
    for path in get_uploads_dir().glob(f"{document_id}_*"):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    logger.info(
        "document_deleted",
        document_id=document_id,
        corpus_version=int(corpus_version),
    )
    return True, int(corpus_version)


async def resolve_document_file(
    pool: asyncpg.Pool,
    document_id: str,
    corpus_dir: str = "/app/data/corpus",
) -> tuple[str, str, Path | None, str | None] | None:
    """Resolve an indexed document to its original stored file (or chunk fallback)."""
    doc_uuid = uuid.UUID(document_id)
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT id, filename, file_type FROM documents WHERE id = $1",
            doc_uuid,
        )
        if row is None:
            return None

        filename = str(row["filename"])
        file_type = str(row["file_type"])

        uploads = get_uploads_dir()
        for candidate in sorted(uploads.glob(f"{doc_uuid}_*")):
            if candidate.is_file():
                return filename, file_type, candidate, None

        corpus_candidate = Path(corpus_dir) / Path(filename).name
        if corpus_candidate.is_file():
            return filename, file_type, corpus_candidate, None

        # Graceful fallback if document pre-dates upload persistence
        chunk_rows = await conn.fetch(
            """
            SELECT page_number, section_title, content
            FROM chunks
            WHERE document_id = $1
            ORDER BY page_number ASC, chunk_index ASC
            """,
            doc_uuid,
        )
    parts: list[str] = []
    last_page: int | None = None
    for ch in chunk_rows:
        p = int(ch["page_number"])
        if p != last_page:
            parts.append(f"\n=== Page {p} ({ch['section_title'] or 'Section'}) ===\n")
            last_page = p
        parts.append(str(ch["content"]))
    fallback_text = "\n\n".join(parts).strip() or f"{filename} (no extracted text)"
    return filename, "txt", None, fallback_text


async def auto_seed_if_empty(
    pool: asyncpg.Pool,
    embedder: EmbedderService,
    corpus_dir: str,
) -> int:
    """Seed documents from corpus_dir on first boot when documents table is empty."""
    path = Path(corpus_dir)
    if not path.exists():
        logger.warning("seed_corpus_dir_missing", corpus_dir=corpus_dir)
        return 0

    async with pool.acquire() as conn:
        existing_count = await conn.fetchval("SELECT COUNT(*) FROM documents")
    if int(existing_count or 0) > 0:
        logger.info("auto_seed_skipped_non_empty", existing_count=int(existing_count))
        return 0

    files = sorted(
        p for p in path.iterdir() if p.is_file() and p.suffix.lower() in {".pdf", ".txt"}
    )
    ingested = 0
    for file_path in files:
        raw = file_path.read_bytes()
        await ingest_document(pool, embedder, file_path.name, raw)
        ingested += 1
    logger.info("auto_seed_completed", ingested=ingested, corpus_dir=corpus_dir)
    return ingested
