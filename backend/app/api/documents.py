"""Document upload, listing, and deletion endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse

from app.ingestion.parser import (
    CorruptDocumentError,
    EncryptedPDFError,
    ScannedPDFNoTextError,
)
from app.ingestion.service import (
    delete_document,
    ingest_document,
    list_documents,
    resolve_document_file,
)

router = APIRouter(prefix="/api/documents", tags=["documents"])

_ALLOWED_EXTENSIONS = {".pdf", ".txt"}
_MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB per file guard


@router.post("/upload")
async def upload_documents(
    request: Request,
    files: list[UploadFile] = File(...),
) -> dict:
    """Upload one or more PDF/TXT files with SHA-256 idempotency."""
    if not files:
        raise HTTPException(status_code=400, detail="No files provided.")

    pool = request.app.state.db_pool
    embedder = request.app.state.embedder
    results = []
    latest_version = 1

    for upload in files:
        filename = upload.filename or "untitled.txt"
        lower = filename.lower()
        if not any(lower.endswith(ext) for ext in _ALLOWED_EXTENSIONS):
            raise HTTPException(
                status_code=400,
                detail=f"Unsupported file '{filename}'. Only PDF and TXT are allowed.",
            )
        raw_bytes = await upload.read()
        if len(raw_bytes) > _MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"File '{filename}' exceeds the 100 MB upload limit.",
            )
        try:
            res = await ingest_document(pool, embedder, filename, raw_bytes)
        except ScannedPDFNoTextError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except (EncryptedPDFError, CorruptDocumentError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        latest_version = res.corpus_version
        results.append(
            {
                "id": res.id,
                "filename": res.filename,
                "file_hash": res.file_hash,
                "file_type": res.file_type,
                "page_count": res.page_count,
                "language": res.language,
                "status": res.status,
                "chunk_count": res.chunk_count,
                "deduplicated": res.deduplicated,
            }
        )

    return {"documents": results, "corpus_version": latest_version}


@router.get("")
async def get_documents(request: Request) -> dict:
    """List all indexed documents along with current corpus_version."""
    pool = request.app.state.db_pool
    docs, corpus_version = await list_documents(pool)
    return {"documents": docs, "total": len(docs), "corpus_version": corpus_version}


@router.delete("/{document_id}")
async def remove_document(request: Request, document_id: str) -> dict:
    """Delete a document and atomically bump corpus_version."""
    try:
        uuid.UUID(document_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid document UUID.") from exc

    pool = request.app.state.db_pool
    deleted, corpus_version = await delete_document(pool, document_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Document not found.")

    return {
        "deleted": True,
        "id": document_id,
        "corpus_version": corpus_version,
    }


@router.api_route("/{document_id}/file", methods=["GET", "HEAD"])
async def stream_document_file(request: Request, document_id: str) -> Response:
    """Stream the original PDF or UTF-8 TXT document inline for the full in-app viewer."""
    try:
        uuid.UUID(document_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid document UUID.") from exc

    pool = request.app.state.db_pool
    corpus_dir = request.app.state.settings.seed_corpus_dir
    resolved = await resolve_document_file(pool, document_id, corpus_dir=corpus_dir)
    if resolved is None:
        raise HTTPException(status_code=404, detail="Document not found.")

    filename, file_type, disk_path, fallback_text = resolved
    safe_header_name = filename.replace('"', "").replace("\n", "").replace("\r", "")
    disposition = f'inline; filename="{safe_header_name}"'

    if disk_path is not None:
        media_type = (
            "application/pdf"
            if file_type.lower() == "pdf" or disk_path.suffix.lower() == ".pdf"
            else "text/plain; charset=utf-8"
        )
        return FileResponse(
            path=str(disk_path),
            media_type=media_type,
            headers={
                "Content-Disposition": disposition,
                "Cache-Control": "private, max-age=300",
            },
        )

    return Response(
        content=fallback_text or "",
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": disposition,
            "Cache-Control": "private, max-age=60",
        },
    )
