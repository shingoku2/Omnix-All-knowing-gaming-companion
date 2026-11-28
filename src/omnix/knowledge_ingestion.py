"""
Knowledge Ingestion Pipeline
Handles extraction of text from various sources (files, URLs, notes)
"""

import ipaddress
import logging
import os
import re
import socket
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlparse

logger = logging.getLogger(__name__)


class IngestionError(Exception):
    """Base exception for ingestion errors"""

    pass


class FileIngestor:
    """Handles text extraction from files"""

    @staticmethod
    def _validate_file_path(file_path: str) -> str:
        """
        Validate and sanitize file path to prevent path traversal attacks

        Args:
            file_path: User-provided file path

        Returns:
            Validated absolute path

        Raises:
            IngestionError: If path is invalid or outside allowed directories
        """
        try:
            # Convert to absolute path and resolve symlinks
            abs_path = Path(file_path).resolve()

            # Resolve the allowed roots too. Temporary directories and user homes can
            # contain aliases (for example, /var -> /private/var on macOS), and
            # comparing a resolved file against an unresolved root rejects valid files.
            home = Path.home().resolve()
            allowed_bases = [
                home,  # User's home directory
                (home / "Documents").resolve(),  # Common documents folder
                (home / "Downloads").resolve(),  # Common downloads folder
            ]

            # Check if the path is within any allowed base directory
            is_allowed = False
            for base in allowed_bases:
                try:
                    # This will raise ValueError if abs_path is not relative to base
                    abs_path.relative_to(base)
                    is_allowed = True
                    break
                except ValueError:
                    continue

            if not is_allowed:
                raise IngestionError(
                    f"Access denied: File must be within user directories (Home, Documents, or Downloads). "
                    f"Path provided: {abs_path}"
                )

            # Verify file exists and is actually a file (not a directory)
            if not abs_path.exists():
                raise IngestionError(f"File not found: {abs_path}")

            if not abs_path.is_file():
                raise IngestionError(f"Path is not a file: {abs_path}")

            return str(abs_path)

        except IngestionError:
            raise
        except Exception as e:
            logger.error(f"Path validation failed for {file_path}: {e}")
            raise IngestionError(f"Invalid file path: {e}")

    @staticmethod
    def ingest_text_file(file_path: str) -> str:
        """
        Extract text from plain text file

        Args:
            file_path: Path to text file

        Returns:
            Extracted text content
        """
        # Validate path first
        validated_path = FileIngestor._validate_file_path(file_path)

        try:
            with open(validated_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
            logger.info(f"Extracted text from file: {validated_path}")
            return content
        except Exception as e:
            logger.error(f"Failed to read text file {validated_path}: {e}")
            raise IngestionError(f"Failed to read text file: {e}")

    @staticmethod
    def ingest_markdown_file(file_path: str) -> str:
        """
        Extract text from markdown file (strip markdown syntax)

        Args:
            file_path: Path to markdown file

        Returns:
            Extracted text content
        """
        # Validate path first
        validated_path = FileIngestor._validate_file_path(file_path)

        try:
            with open(validated_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()

            # Simple markdown stripping (keep text, remove formatting)
            # Remove code blocks
            content = re.sub(r"```[\s\S]*?```", "", content)
            # Remove inline code
            content = re.sub(r"`[^`]+`", "", content)
            # Remove headers (but keep the text)
            content = re.sub(r"^#+\s+", "", content, flags=re.MULTILINE)
            content = re.sub(r"\n#+\s+", "\n", content)
            # Remove images BEFORE links so ![alt](url) isn't partially matched as a link
            content = re.sub(r"!\[([^\]]*)\]\([^\)]+\)", "", content)
            # Remove links but keep text
            content = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", content)
            # Remove bold/italic markers (avoid stripping snake_case underscores inside words)
            content = re.sub(r"\*\*([^*]+)\*\*", r"\1", content)
            content = re.sub(r"\*([^*]+)\*", r"\1", content)
            content = re.sub(r"(?<!\w)__([^_]+)__(?!\w)", r"\1", content)
            content = re.sub(r"(?<!\w)_([^_]+)_(?!\w)", r"\1", content)

            logger.info(f"Extracted text from markdown: {validated_path}")
            return content.strip()

        except Exception as e:
            logger.error(f"Failed to read markdown file {validated_path}: {e}")
            raise IngestionError(f"Failed to read markdown file: {e}")

    @staticmethod
    def ingest_pdf_file(file_path: str) -> str:
        """
        Extract text from PDF file

        Args:
            file_path: Path to PDF file

        Returns:
            Extracted text content
        """
        # Validate path first
        validated_path = FileIngestor._validate_file_path(file_path)

        try:
            # Use the maintained pypdf package for text extraction.
            try:
                import pypdf

                text_parts = []
                with open(validated_path, "rb") as f:
                    pdf_reader = pypdf.PdfReader(f)
                    for page in pdf_reader.pages:
                        text = page.extract_text()
                        if text:
                            text_parts.append(text)

                content = "\n\n".join(text_parts)
                logger.info(f"Extracted text from PDF (pypdf): {validated_path}")
                return content

            except ImportError:
                logger.warning("pypdf not available; trying pdfplumber")

                # Try pdfplumber as fallback
                try:
                    import pdfplumber

                    text_parts = []
                    with pdfplumber.open(validated_path) as pdf:
                        for pdf_page in pdf.pages:
                            text = pdf_page.extract_text()
                            if text:
                                text_parts.append(text)

                    content = "\n\n".join(text_parts)
                    logger.info(f"Extracted text from PDF (pdfplumber): {validated_path}")
                    return content

                except ImportError:
                    logger.error("No PDF library available. Install pypdf or pdfplumber")
                    raise IngestionError(
                        "PDF support not available. Install with: pip install pypdf"
                    )

        except IngestionError:
            raise
        except Exception as e:
            logger.error(f"Failed to read PDF file {validated_path}: {e}")
            raise IngestionError(f"Failed to read PDF file: {e}")

    @staticmethod
    def ingest_file(file_path: str) -> str:
        """
        Auto-detect file type and extract text

        Args:
            file_path: Path to file

        Returns:
            Extracted text content
        """
        # Validate path first (this also checks existence)
        validated_path = FileIngestor._validate_file_path(file_path)

        # Detect file type by extension
        ext = Path(validated_path).suffix.lower()

        if ext in [".txt", ".log"]:
            return FileIngestor.ingest_text_file(validated_path)
        elif ext in [".md", ".markdown"]:
            return FileIngestor.ingest_markdown_file(validated_path)
        elif ext == ".pdf":
            return FileIngestor.ingest_pdf_file(validated_path)
        else:
            # Try as text file
            logger.warning(f"Unknown file type {ext}, attempting text extraction")
            return FileIngestor.ingest_text_file(validated_path)


class URLIngestor:
    """Handles text extraction from web URLs"""

    DEFAULT_TIMEOUT = 15
    MAX_REDIRECTS = 5

    @staticmethod
    def _assert_public_url(url: str) -> None:
        """Reject URLs that target loopback/private/link-local/reserved/non-global
        addresses to prevent SSRF against internal services (e.g. cloud
        metadata endpoints, CGNAT, LAN admin panels) via knowledge pack imports.
        """
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            raise IngestionError(f"Unsupported URL scheme: {parsed.scheme!r}")

        hostname = parsed.hostname
        if not hostname:
            raise IngestionError("URL has no hostname")

        try:
            addrinfo = socket.getaddrinfo(hostname, None)
        except socket.gaierror as exc:
            raise IngestionError(f"Could not resolve host {hostname!r}: {exc}")

        for family, _, _, _, sockaddr in addrinfo:
            ip = ipaddress.ip_address(sockaddr[0])
            check_ip = getattr(ip, "ipv4_mapped", None) or ip
            if (
                not check_ip.is_global
                or check_ip.is_loopback
                or check_ip.is_private
                or check_ip.is_link_local
                or check_ip.is_reserved
                or check_ip.is_multicast
                or check_ip.is_unspecified
            ):
                raise IngestionError(
                    f"Refusing to fetch URL resolving to a non-public address: "
                    f"{hostname} -> {ip}"
                )

    @staticmethod
    def ingest_url(url: str, timeout: int = DEFAULT_TIMEOUT) -> str:
        """
        Fetch and extract main text from URL

        Args:
            url: Web URL to fetch
            timeout: Request timeout in seconds

        Returns:
            Extracted text content
        """
        try:
            import requests
            from bs4 import BeautifulSoup
        except ImportError:
            logger.error("requests and beautifulsoup4 required for URL ingestion")
            raise IngestionError("URL support requires: pip install requests beautifulsoup4")

        try:
            # Fetch URL, validating both the initial target and every
            # redirect hop so requests can't be bounced through a public
            # host into an internal one (SSRF).
            headers = {"User-Agent": "Mozilla/5.0 (Gaming AI Assistant Knowledge Pack Ingestion)"}
            effective_timeout = timeout or URLIngestor.DEFAULT_TIMEOUT

            current_url = url
            for _ in range(URLIngestor.MAX_REDIRECTS + 1):
                URLIngestor._assert_public_url(current_url)
                response = requests.get(
                    current_url,
                    timeout=(effective_timeout, effective_timeout),
                    headers=headers,
                    allow_redirects=False,
                )
                if response.is_redirect or response.is_permanent_redirect:
                    next_url = response.headers.get("Location")
                    if not next_url:
                        break
                    current_url = requests.compat.urljoin(current_url, next_url)
                    continue
                break
            else:
                raise IngestionError("Too many redirects")

            response.raise_for_status()

            # Parse HTML
            soup = BeautifulSoup(response.content, "html.parser")

            # Remove script and style elements
            for script in soup(["script", "style", "nav", "footer", "header"]):
                script.decompose()

            # Extract text
            # Try to find main content area first
            main_content = (
                soup.find("main")
                or soup.find("article")
                or soup.find("div", attrs={"role": "main"})
            )

            if main_content:
                text = main_content.get_text(separator="\n", strip=True)
            else:
                # Fallback to body
                text = soup.get_text(separator="\n", strip=True)

            # Clean up extra whitespace
            lines = [line.strip() for line in text.split("\n") if line.strip()]
            content = "\n".join(lines)

            logger.info(f"Extracted text from URL: {url} ({len(content)} chars)")
            return content

        except IngestionError:
            raise
        except requests.RequestException as e:
            logger.error(f"Failed to fetch URL {url}: {e}")
            raise IngestionError(f"Failed to fetch URL: {e}")
        except Exception as e:
            logger.error(f"Failed to extract text from URL {url}: {e}")
            raise IngestionError(f"Failed to extract text: {e}")


class NoteIngestor:
    """Handles plain text notes (no processing needed)"""

    @staticmethod
    def ingest_note(content: str) -> str:
        """
        Process note content (just validation and cleanup)

        Args:
            content: Note text content

        Returns:
            Cleaned content
        """
        if not content or not content.strip():
            raise IngestionError("Note content is empty")

        return content.strip()


class IngestionPipeline:
    """
    Main ingestion pipeline that coordinates all ingestors
    """

    def __init__(self):
        self.file_ingestor = FileIngestor()
        self.url_ingestor = URLIngestor()
        self.note_ingestor = NoteIngestor()

    def ingest(self, source_type: str, **kwargs) -> str:
        """
        Ingest content based on source type

        Args:
            source_type: Type of source ('file', 'url', 'note')
            **kwargs: Type-specific parameters
                - file: file_path
                - url: url, timeout (optional)
                - note: content

        Returns:
            Extracted text content

        Raises:
            IngestionError: If ingestion fails
        """
        try:
            if source_type == "file":
                file_path = kwargs.get("file_path")
                if not file_path:
                    raise IngestionError("file_path required for file source")
                return self.file_ingestor.ingest_file(file_path)

            elif source_type == "url":
                url = kwargs.get("url")
                if not url:
                    raise IngestionError("url required for url source")
                timeout = kwargs.get("timeout", URLIngestor.DEFAULT_TIMEOUT)
                return self.url_ingestor.ingest_url(url, timeout=timeout)

            elif source_type == "note":
                content = kwargs.get("content")
                if content is None:
                    raise IngestionError("content required for note source")
                return self.note_ingestor.ingest_note(content)

            else:
                raise IngestionError(f"Unknown source type: {source_type}")

        except IngestionError:
            raise
        except Exception as e:
            logger.error(f"Unexpected error during ingestion: {e}", exc_info=True)
            raise IngestionError(f"Ingestion failed: {e}")

    def ingest_batch(self, sources: List[dict]) -> List[Optional[str]]:
        """
        Ingest multiple sources without mutating caller input dictionaries.

        Args:
            sources: List of source dictionaries with 'type' and type-specific params

        Returns:
            List of extracted contents (None for failures)
        """
        results: List[Optional[str]] = []
        for source in sources:
            try:
                source_copy = dict(source)
                source_type = source_copy.pop("type")
                content = self.ingest(source_type, **source_copy)
                results.append(content)
            except Exception as e:
                logger.error(f"Failed to ingest source: {e}")
                results.append(None)

        return results


# Global ingestion pipeline instance
_ingestion_pipeline: Optional[IngestionPipeline] = None


def get_ingestion_pipeline() -> IngestionPipeline:
    """Get or create the global ingestion pipeline instance"""
    global _ingestion_pipeline
    if _ingestion_pipeline is None:
        _ingestion_pipeline = IngestionPipeline()
    return _ingestion_pipeline
