import io
import logging
from typing import List, Optional
from fastapi import APIRouter, UploadFile, File, Form
from app.services.research_service import research_service
from app.schemas.research import (
    ResearchRequest,
    InterviewRequest,
    ResearchResponse,
    SampleFilingItem,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/research", tags=["Vernacular Multimodal Research"])


def _extract_text_from_upload(content_bytes: bytes, filename: Optional[str]) -> str:
    """
    Extracts readable text from uploaded NSE/BSE PDF filings using pypdf,
    falling back cleanly to UTF-8 text decoding for plain-text files.
    """
    is_pdf = (filename or "").lower().endswith(".pdf") or content_bytes.lstrip().startswith(b"%PDF")
    if is_pdf:
        try:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(content_bytes))
            pages_text = [(page.extract_text() or "").strip() for page in reader.pages]
            extracted = "\n\n".join(p for p in pages_text if p)
            if extracted.strip():
                return extracted
        except Exception as e:
            logger.warning(f"PDF text extraction failed for {filename}: {e}. Falling back to raw text decode.")

    try:
        decoded = content_bytes.decode("utf-8", errors="ignore").strip()
        if decoded:
            return decoded
    except Exception:
        pass
    return f"Binary content received from {filename} ({len(content_bytes)} bytes)."


@router.post("/analyze", response_model=ResearchResponse)
async def analyze_announcement(request: ResearchRequest):
    """
    Parses corporate filings or quarterly announcements using the configured Gemini Research model.
    Returns impact on operating margins (in bps), management commentary, and vernacular summaries.
    """
    return research_service.analyze_filing(request)


@router.post("/interview", response_model=ResearchResponse)
async def analyze_interview_transcript(request: InterviewRequest):
    """
    Analyzes CEO / Management interviews (including YouTube transcripts).
    Extracts margin trajectory guidance, forward-looking statements, and vernacular summaries.
    """
    return research_service.analyze_interview(request)


@router.get("/samples", response_model=List[SampleFilingItem])
async def get_sample_filings():
    """
    Provides catalog of pre-loaded Indian corporate filings for quick testing and UI demo.
    """
    return research_service.get_sample_filings()


@router.post("/upload", response_model=ResearchResponse)
async def upload_and_analyze_filing(
    file: UploadFile = File(...),
    company_name: Optional[str] = Form("NSE Listed Company"),
    language: Optional[str] = Form("en")
):
    """
    Direct upload endpoint for NSE corporate filings (PDF or text).
    """
    content_bytes = await file.read()
    extracted_text = _extract_text_from_upload(content_bytes, file.filename)

    req = ResearchRequest(
        document_text=extracted_text,
        company_name=company_name or file.filename,
        announcement_type="Uploaded Filing",
        language=language or "en"
    )
    return research_service.analyze_filing(req)
