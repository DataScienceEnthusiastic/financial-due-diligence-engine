"""Format-dispatching extraction service coordinating independent readers."""

import mimetypes
from pathlib import Path
from typing import Optional

from due_diligence.config.settings import ExtractionSettings
from due_diligence.extraction.csv_reader import CSVReader
from due_diligence.extraction.excel_reader import ExcelReader
from due_diligence.extraction.exceptions import (
    ConfigurationOrGateError,
    InputNotFoundError,
    UnsupportedFormatError,
)
from due_diligence.extraction.pdf_backend import PDFLayoutBackend
from due_diligence.extraction.pdf_reader import PDFReader
from due_diligence.extraction.schemas import ExtractedDocument
from due_diligence.extraction.txt_reader import TXTReader

SUPPORTED_EXTENSIONS: dict[str, str] = {
    ".pdf": "pdf",
    ".txt": "txt",
    ".csv": "csv",
    ".xlsx": "xlsx",
    ".xls": "xls",
}

_MIME_FALLBACK: dict[str, str] = {
    "application/pdf": "pdf",
    "text/plain": "txt",
    "text/csv": "csv",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "application/vnd.ms-excel": "xls",
}


class ExtractionService:
    """Routes supported financial documents to the appropriate independent reader."""

    def __init__(
        self,
        settings: Optional[ExtractionSettings] = None,
        pdf_backend: Optional[PDFLayoutBackend] = None,
    ) -> None:
        self.settings = settings or ExtractionSettings()
        self._pdf_backend = pdf_backend
        self._pdf_reader = PDFReader(settings=self.settings, backend=self._pdf_backend)
        self._txt_reader = TXTReader(settings=self.settings)
        self._csv_reader = CSVReader(settings=self.settings)
        self._excel_reader = ExcelReader(settings=self.settings)

    def identify_format(self, file_path: Path) -> str:
        """Identify canonical file format from extension or MIME type."""
        ext = file_path.suffix.lower()
        if ext in SUPPORTED_EXTENSIONS:
            return SUPPORTED_EXTENSIONS[ext]

        mime_type, _ = mimetypes.guess_type(file_path.name)
        if mime_type and mime_type in _MIME_FALLBACK:
            return _MIME_FALLBACK[mime_type]

        raise UnsupportedFormatError(
            f"Unsupported document format '{ext or '<none>'}' for file '{file_path.name}'. "
            f"Supported formats: {sorted(SUPPORTED_EXTENSIONS.keys())}."
        )

    def verify_pdf_licensing_gate(self) -> None:
        """Ensure docs/pdf_backend_decision.md exists before executing PDF extraction."""
        if self._pdf_backend is not None:
            return
        repo_root = Path(__file__).resolve().parents[3]
        gate_doc = repo_root / "docs" / "pdf_backend_decision.md"
        if not gate_doc.is_file():
            raise ConfigurationOrGateError(
                f"PDF backend licensing decision document not found at {gate_doc}."
            )

    def extract(
        self,
        file_path: Path,
        asset_dir: Optional[Path] = None,
    ) -> ExtractedDocument:
        """Validate input, dispatch to the appropriate reader, and validate output schema."""
        path = Path(file_path)
        if not path.exists() or not path.is_file():
            raise InputNotFoundError(f"Input file does not exist: {path}")

        fmt = self.identify_format(path)
        if fmt == "pdf":
            self.verify_pdf_licensing_gate()
            doc = self._pdf_reader.read(path, asset_dir=asset_dir)
        elif fmt == "txt":
            doc = self._txt_reader.read(path)
        elif fmt == "csv":
            doc = self._csv_reader.read(path)
        elif fmt in ("xlsx", "xls"):
            doc = self._excel_reader.read(path, asset_dir=asset_dir)
        else:
            raise UnsupportedFormatError(f"No reader registered for format '{fmt}'.")

        return ExtractedDocument.model_validate(doc.model_dump())
