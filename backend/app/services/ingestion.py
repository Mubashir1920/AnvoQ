"""
Ingestion Pipeline — Parse -> Chunk -> Embed -> Store
------------------------------------------------------
Adapted from the ingestion_pipeline.py prototype: same parse/chunk/embed/store
logic, now DB- and Supabase-Storage-aware so it can run as a FastAPI
BackgroundTask and track progress on the `documents` row (build-spec.md §5.1).
"""

import asyncio
import io
import logging
import os
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path

# llama-index's SentenceSplitter loads tiktoken's cl100k_base encoding on
# first use and, by default, caches the download inside its own package dir —
# read-only on Vercel. Point the cache at the temp dir instead (must be set
# before llama_index is imported/used; setdefault keeps any explicit value).
os.environ.setdefault("TIKTOKEN_CACHE_DIR", os.path.join(tempfile.gettempdir(), "tiktoken_cache"))

from llama_index.core.node_parser import SentenceSplitter  # noqa: E402
from llama_index.readers.file import PDFReader  # noqa: E402
from PIL import Image  # noqa: E402
from qdrant_client import AsyncQdrantClient  # noqa: E402
from qdrant_client.models import (  # noqa: E402
    Distance,
    Document as QdrantDocument,
    FieldCondition,
    Filter,
    FilterSelector,
    MatchValue,
    Modifier,
    PointStruct,
    SparseVectorParams,
    VectorParams,
)

from app.config import get_settings  # noqa: E402
from app.db.base import async_session_factory  # noqa: E402
from app.db.models import Document  # noqa: E402
from app.services import storage  # noqa: E402
from app.services.model_singletons import DENSE_DIM, SPARSE_MODEL, EmbeddingService  # noqa: E402

logger = logging.getLogger(__name__)

CHUNK_SIZE = 512
CHUNK_OVERLAP = 50
UPSERT_BATCH_SIZE = 128

# A page with fewer extracted characters than this is treated as image-only
# (scanned page, embedded photo of a document, etc.) and re-read via OCR.
# Real text pages practically never fall this low; blank/near-blank pages do,
# but those OCR to empty text too, so treating them the same is harmless.
OCR_MIN_CHARS = 20
OCR_RENDER_DPI = 300

# On a page that already has a real text layer, only OCR embedded images
# clearing both floors below — skips thin decorative rules/underlines (wide
# but very short) and small logos/icons/bullets (square but tiny), while
# still catching a pasted screenshot/photo, which is often wide but well
# under 200px tall.
OCR_MIN_IMAGE_AREA = 40_000
OCR_MIN_IMAGE_SIDE = 60
# Drop OCR results shorter than this on embedded images — filters noise from
# decorative photos/art rather than genuine (if short) recovered text.
OCR_MIN_IMAGE_TEXT_CHARS = 3

# OCR is optional. Its Python deps (pymupdf, pytesseract) live in
# requirements-ocr.txt, not requirements.txt: pymupdf alone pulls in ~200 MB
# (onnxruntime + layout models), which pushes the Vercel bundle past its
# 500 MB limit, and the Tesseract binary isn't available on Vercel anyway.
# Without OCR, image-only pages contribute no text instead of failing the
# whole ingestion. Install requirements-ocr.txt + Tesseract to enable it.
try:
    import pymupdf
    import pytesseract
except ImportError:
    pymupdf = pytesseract = None

_tesseract_cmd = get_settings().tesseract_cmd
if pytesseract is not None and _tesseract_cmd:
    pytesseract.pytesseract.tesseract_cmd = _tesseract_cmd

OCR_AVAILABLE = pytesseract is not None and shutil.which(_tesseract_cmd or "tesseract") is not None
if not OCR_AVAILABLE:
    logger.warning("OCR unavailable (pymupdf/pytesseract or Tesseract binary missing); image-only PDF content is skipped")


async def create_kb_collection(qdrant: AsyncQdrantClient, kb_id: uuid.UUID) -> str:
    """Creates a Qdrant collection for a new KB with two named vectors:
    'dense' (OpenRouter embedding) and 'sparse' (BM25, computed server-side
    by Qdrant Cloud Inference). BM25 vectors only carry term frequencies —
    the IDF modifier is what makes Qdrant weight rare terms higher at query
    time, so it's required for BM25 to rank sensibly."""
    collection_name = f"kb_{kb_id}"
    await qdrant.create_collection(
        collection_name=collection_name,
        vectors_config={"dense": VectorParams(size=DENSE_DIM, distance=Distance.COSINE)},
        sparse_vectors_config={"sparse": SparseVectorParams(modifier=Modifier.IDF)},
    )
    # Required for delete_document_points' filter-delete by document_id —
    # Qdrant rejects filtering on an unindexed payload field.
    await qdrant.create_payload_index(
        collection_name=collection_name, field_name="document_id", field_schema="keyword"
    )
    return collection_name


def _pixmap_to_pil(pixmap: "pymupdf.Pixmap") -> Image.Image:
    # Normalize to a plain RGB/gray raster before handing it to pytesseract —
    # embedded images can come in CMYK, indexed, or with an alpha channel,
    # none of which every Pillow/tesseract build round-trips reliably.
    if pixmap.colorspace is None or pixmap.colorspace.n not in (1, 3):
        pixmap = pymupdf.Pixmap(pymupdf.csRGB, pixmap)
    if pixmap.alpha:
        pixmap = pymupdf.Pixmap(pixmap, 0)
    return Image.open(io.BytesIO(pixmap.tobytes("png")))


def _ocr_full_page(pdf: "pymupdf.Document", page_index: int) -> str:
    """Renders a whole page to an image and OCRs it — for pages with no
    usable text layer at all (scanned pages, a page that's just a photo of a
    document)."""
    zoom = OCR_RENDER_DPI / 72
    pixmap = pdf[page_index].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
    return pytesseract.image_to_string(_pixmap_to_pil(pixmap))


def _ocr_embedded_images(pdf: "pymupdf.Document", page_index: int) -> str:
    """OCRs each sufficiently large embedded raster image on a page that
    already has a real text layer — catches a screenshot/photo pasted into an
    otherwise-digital page, which the whole-page blank check can't see since
    the page's real text alone already clears OCR_MIN_CHARS.

    Renders the image's on-page placement rect via the page itself
    (get_pixmap(clip=...)) rather than pulling the raw XObject via
    pymupdf.Pixmap(doc, xref) — a soft-masked image (smask set, common for
    exported "styled" content like a shaded callout box) comes back solid
    black from the raw pull, since the mask that makes it visible lives in a
    separate PDF object the raw pixmap ignores. Rendering the page region
    composites it correctly, exactly like a PDF viewer would."""
    page = pdf[page_index]
    matrix = pymupdf.Matrix(OCR_RENDER_DPI / 72, OCR_RENDER_DPI / 72)
    snippets = []
    seen_rects: set[tuple[int, int, int, int]] = set()
    for xref, _smask, width, height, *_rest in page.get_images(full=True):
        if width * height < OCR_MIN_IMAGE_AREA or min(width, height) < OCR_MIN_IMAGE_SIDE:
            continue
        for rect in page.get_image_rects(xref):
            key = (round(rect.x0), round(rect.y0), round(rect.x1), round(rect.y1))
            if key in seen_rects:
                continue
            seen_rects.add(key)
            pixmap = page.get_pixmap(clip=rect, matrix=matrix)
            text = pytesseract.image_to_string(_pixmap_to_pil(pixmap))
            if len(text.strip()) >= OCR_MIN_IMAGE_TEXT_CHARS:
                snippets.append(text)
    return "\n\n".join(snippets)


def _parse_pdf(content: bytes) -> str:
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp.write(content)
        tmp_path = Path(tmp.name)
    try:
        docs = PDFReader().load_data(file=tmp_path)
        pages = [d.text for d in docs]

        if not OCR_AVAILABLE:
            return "\n\n".join(pages)

        with pymupdf.open(tmp_path) as pdf:
            for i, text in enumerate(pages):
                if len(text.strip()) < OCR_MIN_CHARS:
                    # Next to no extracted text — almost always a scanned or
                    # image-only page rather than a genuinely blank one.
                    pages[i] = _ocr_full_page(pdf, i)
                else:
                    image_text = _ocr_embedded_images(pdf, i)
                    if image_text:
                        pages[i] = f"{text}\n\n{image_text}"

        return "\n\n".join(pages)
    finally:
        tmp_path.unlink(missing_ok=True)


def parse_document(content: bytes, file_type: str) -> str:
    if file_type == "pdf":
        return _parse_pdf(content)
    raise ValueError(f"Unsupported file_type: {file_type}")


@dataclass
class Chunk:
    text: str
    chunk_index: int


def chunk_text(raw_text: str) -> list[Chunk]:
    splitter = SentenceSplitter(chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP)
    pieces = splitter.split_text(raw_text)
    return [Chunk(text=p, chunk_index=i) for i, p in enumerate(pieces)]


async def store_chunks(
    qdrant: AsyncQdrantClient,
    collection_name: str,
    chunks: list[Chunk],
    dense_vectors: list[list[float]],
    org_id: uuid.UUID,
    kb_id: uuid.UUID,
    document_id: uuid.UUID,
    document_title: str,
) -> int:
    points = []
    for chunk, dense_vec in zip(chunks, dense_vectors, strict=True):
        points.append(
            PointStruct(
                id=str(uuid.uuid4()),
                vector={
                    "dense": dense_vec,
                    # Raw text — the Qdrant cluster turns it into a BM25
                    # sparse vector itself (client has cloud_inference=True).
                    "sparse": QdrantDocument(text=chunk.text, model=SPARSE_MODEL),
                },
                payload={
                    "text": chunk.text,
                    "chunk_index": chunk.chunk_index,
                    "org_id": str(org_id),
                    "kb_id": str(kb_id),
                    "document_id": str(document_id),
                    "document_title": document_title,
                },
            )
        )

    # Batched so a large document doesn't exceed Qdrant's request size limit
    # (2048-dim dense vectors serialize to ~40KB of JSON per point).
    for start in range(0, len(points), UPSERT_BATCH_SIZE):
        await qdrant.upsert(collection_name=collection_name, points=points[start : start + UPSERT_BATCH_SIZE])
    return len(points)


async def delete_kb_collection(qdrant: AsyncQdrantClient, kb_id: uuid.UUID) -> None:
    """Drops the entire Qdrant collection backing a KB, e.g. when the KB itself is deleted."""
    await qdrant.delete_collection(collection_name=f"kb_{kb_id}")


async def delete_document_points(qdrant: AsyncQdrantClient, kb_id: uuid.UUID, document_id: uuid.UUID) -> None:
    """Removes every chunk belonging to one document from its KB's collection."""
    await qdrant.delete(
        collection_name=f"kb_{kb_id}",
        points_selector=FilterSelector(
            filter=Filter(must=[FieldCondition(key="document_id", match=MatchValue(value=str(document_id)))])
        ),
    )


async def run_ingestion(
    qdrant: AsyncQdrantClient,
    embedder: EmbeddingService,
    document_id: uuid.UUID,
    org_id: uuid.UUID,
    kb_id: uuid.UUID,
    document_title: str,
    file_path: str,
    file_type: str,
) -> None:
    """Full parse -> chunk -> embed -> store flow for one document, run as a
    FastAPI BackgroundTask. Owns its own DB session since the request's
    session is gone by the time this runs, and tracks progress on the
    `documents` row (pending -> indexing -> ready/error)."""
    async with async_session_factory() as db:
        document = await db.get(Document, document_id)
        if document is None:
            return
        document.status = "indexing"
        await db.commit()

        try:
            content = await storage.download_document(file_path)
            raw_text = await asyncio.to_thread(parse_document, content, file_type)
            chunks = chunk_text(raw_text)

            if not chunks:
                document.status = "error"
                document.progress_message = "No text extracted from document"
                await db.commit()
                return

            dense_vectors = await embedder.embed_passages([c.text for c in chunks])

            collection_name = f"kb_{kb_id}"
            stored_count = await store_chunks(
                qdrant=qdrant,
                collection_name=collection_name,
                chunks=chunks,
                dense_vectors=dense_vectors,
                org_id=org_id,
                kb_id=kb_id,
                document_id=document_id,
                document_title=document_title,
            )

            document.status = "ready"
            document.chunk_count = stored_count
            document.progress_message = None
            await db.commit()
        except Exception as exc:  # noqa: BLE001 — surface any ingestion failure onto the row
            # store_chunks upserts in batches, so a failure partway through
            # can leave some of this document's chunks behind — drop them so
            # an errored document never shows up in search results.
            try:
                await delete_document_points(qdrant, kb_id, document_id)
            except Exception:  # noqa: BLE001 — best effort; the original error matters more
                logger.exception("Failed to clean up partial chunks for document %s", document_id)
            document.status = "error"
            document.progress_message = str(exc)
            await db.commit()
