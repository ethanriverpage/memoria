#!/usr/bin/env python3
"""
Instagram Export Preprocessor

Organizes Instagram export files and creates cleaned metadata:
- Parses HTML files containing post metadata
- Copies media files to organized output directory
- Creates metadata.json with essential information (captions, GPS, timestamps)
"""

import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from datetime import datetime, timedelta, timezone
from bs4 import BeautifulSoup

from common.detection import resolve_username, detect_from_dirname, DetectionResult
from common.files.scanner import iter_media_files
from common.output.logging import get_processor_logger
from common.output.progress import PHASE_PREPROCESS
from common.output.summary import print_preprocessing_stats
from common.processing import process_parallel_threaded
from common.text.normalize import normalize_text
from processors.preprocess_base import CopyTask, PreprocessorBase

# Standard logger for worker processes and exception logging
logger = logging.getLogger(__name__)
# Standardized processor logger for consistent output
log = get_processor_logger(__name__)


class InstagramPreprocessor(PreprocessorBase):
    """Preprocesses Instagram export by organizing files and cleaning metadata"""

    # Instagram official export (HTML) timestamps are timezone-less strings, but empirically
    # behave like a fixed UTC−08:00 offset (not DST-aware). We interpret them as UTC−08:00
    # and convert to canonical UTC '...Z' for consistent downstream processing.
    _OFFICIAL_EXPORT_TZ = timezone(timedelta(hours=-8))

    # Media type mapping: HTML filename (without extension) -> output media_type
    MEDIA_TYPES = {
        "posts_1": "posts",
        "archived_posts": "archived_posts",
        "reels": "reels",
        "igtv_videos": "reels",  # Legacy format (pre-2023) uses igtv_videos.html
        "stories": "stories",
        "profile_photos": "profile",
        "other_content": "other",
    }

    def __init__(
        self,
        export_path: Path,
        output_dir: Optional[Path] = None,
        threads: Optional[int] = None,
        final_output_dir: Optional[Path] = None,
    ):
        super().__init__(
            processor_name="Instagram Public Media",
            export_path=export_path,
            output_dir=output_dir,
            threads=threads,
            final_output_dir=final_output_dir,
        )

        self.media_source_dir = self.export_path / "media"

        # Detect export format: new (2025+) vs legacy (2022)
        new_format_html_dir = self.export_path / "your_instagram_activity" / "media"
        legacy_format_html_dir = self.export_path / "content"

        if new_format_html_dir.exists():
            self.html_dir = new_format_html_dir
            self.is_legacy_format = False
        elif legacy_format_html_dir.exists():
            self.html_dir = legacy_format_html_dir
            self.is_legacy_format = True
        else:
            # Will fail validation with clear error
            self.html_dir = new_format_html_dir
            self.is_legacy_format = False

        # Every media file on disk, including names that repeat across folders
        self._media_paths: Set[Path] = set()

        # Statistics specific to this preprocessor (preserves shared keys from base)
        self.stats.update(
            {
                "total_posts": 0,
                "total_media_files": 0,
                "media_copied": 0,
                "duplicate_files": 0,
                # Media present on disk but not referenced by any metadata entry.
                "orphaned_media_files": 0,
                "missing_files": 0,
                "banned_files_skipped": 0,
                "by_type": {},
            }
        )

    def validate_export(self) -> bool:
        """Validate that export directory has required structure."""
        if not self.require_exists(self.export_path, label="Export path"):
            return False

        if not self.require_exists(self.media_source_dir, label="Media directory"):
            return False

        if not self.require_exists(self.html_dir, label="HTML metadata directory"):
            return False

        # Check if at least one HTML file exists
        if not self.require_any_files(self.html_dir, "*.html", label="HTML"):
            return False

        return True

    def detect_username(self) -> DetectionResult:
        """Detect export username using available sources.

        Priority:
        1. personal_information.html - contains Instagram username
        2. Directory name pattern (instagram-username-YYYYMMDD)

        Returns:
            DetectionResult with username and source
        """

        def detect_from_personal_info(path: Path) -> Optional[str]:
            """Extract username from personal_information.html."""
            # Try new format (2025+): personal_information/personal_information/
            new_format_path = (
                path
                / "personal_information"
                / "personal_information"
                / "personal_information.html"
            )
            # Legacy format (2022): personal_information/
            legacy_format_path = (
                path / "personal_information" / "personal_information.html"
            )

            html_path = None
            if new_format_path.exists():
                html_path = new_format_path
            elif legacy_format_path.exists():
                html_path = legacy_format_path

            if not html_path:
                return None

            try:
                with open(html_path, "r", encoding="utf-8") as f:
                    content = f.read()

                # Parse HTML to find Username field
                soup = BeautifulSoup(content, "html.parser")

                # Find all td elements containing "Username"
                for td in soup.find_all("td"):
                    text = td.get_text()
                    if text.startswith("Username"):
                        # Extract the username value after "Username"
                        username = text[len("Username") :].strip()
                        if username:
                            return username
            except Exception:
                return None

            return None

        def detect_from_dirname_instagram(path: Path) -> Optional[str]:
            """Extract username from directory name."""
            return detect_from_dirname(path, "instagram")

        return resolve_username(
            self.export_path,
            [
                ("personal_information.html", detect_from_personal_info),
                ("dirname", detect_from_dirname_instagram),
            ],
        )

    def parse_timestamp(self, timestamp_str: str) -> Optional[str]:
        """
        Convert timestamp string to canonical ISO 8601 format.
        Input formats:
          - New (2025+): "Oct 02, 2022 5:58 pm"
          - Legacy (2022): "Oct 02, 2022, 5:58 PM" (extra comma after year)
        Output format: "2022-10-02T17:58:00Z"
        """
        from common.text.parse import CANONICAL_TIMESTAMP_FORMAT

        # Try both timestamp formats (new format first, then legacy with comma)
        formats = [
            "%b %d, %Y %I:%M %p",  # New format: "Oct 02, 2022 5:58 pm"
            "%b %d, %Y, %I:%M %p",  # Legacy format: "Oct 02, 2022, 5:58 PM"
        ]

        for fmt in formats:
            try:
                dt_local = datetime.strptime(timestamp_str, fmt)
                dt_utc = dt_local.replace(tzinfo=self._OFFICIAL_EXPORT_TZ).astimezone(
                    timezone.utc
                )
                return dt_utc.strftime(CANONICAL_TIMESTAMP_FORMAT)
            except ValueError:
                continue

        # If all formats fail, log the error
        self.log_message(
            "TIMESTAMP_PARSE_ERROR",
            f"Failed to parse timestamp: {timestamp_str}",
            "No matching format found",
        )
        return None

    def extract_gps(self, post_element) -> Tuple[Optional[float], Optional[float]]:
        """
        Extract GPS coordinates from post element
        Returns: (latitude, longitude) or (None, None)
        """
        latitude = None
        longitude = None

        try:
            # Find all table rows
            tables = post_element.find_all("table")
            for table in tables:
                rows = table.find_all("tr")
                for row in rows:
                    # Look for Latitude/Longitude labels
                    label_div = row.find("div", class_="_a6-q")
                    if label_div:
                        label_text = label_div.get_text(strip=True)
                        if label_text == "Latitude":
                            # Find the value in the next div
                            value_divs = row.find_all("div", class_="_a6-q")
                            if len(value_divs) >= 2:
                                try:
                                    latitude = float(value_divs[1].get_text(strip=True))
                                except ValueError:
                                    pass
                        elif label_text == "Longitude":
                            value_divs = row.find_all("div", class_="_a6-q")
                            if len(value_divs) >= 2:
                                try:
                                    longitude = float(
                                        value_divs[1].get_text(strip=True)
                                    )
                                except ValueError:
                                    pass
        except Exception as e:
            self.log_message("GPS_PARSE_ERROR", "Failed to extract GPS", str(e))

        return latitude, longitude

    def extract_additional_metadata(self, post_element) -> Dict:
        """Extract additional metadata fields from tables"""
        metadata = {}

        try:
            tables = post_element.find_all("table")
            for table in tables:
                rows = table.find_all("tr")
                for row in rows:
                    label_div = row.find("div", class_="_a6-q")
                    if label_div:
                        label_text = label_div.get_text(strip=True)
                        # Skip GPS fields (handled separately)
                        if label_text in [
                            "Latitude",
                            "Longitude",
                            "Has Camera Metadata",
                        ]:
                            continue

                        # Get value
                        value_divs = row.find_all("div", class_="_a6-q")
                        if len(value_divs) >= 2:
                            value_text = value_divs[1].get_text(strip=True)
                            if value_text:
                                # Convert field name to snake_case
                                field_name = label_text.lower().replace(" ", "_")
                                metadata[field_name] = value_text
        except Exception as e:
            self.log_message(
                "METADATA_PARSE_ERROR",
                "Failed to extract additional metadata",
                str(e),
            )

        return metadata

    def extract_media_paths(self, post_element) -> List[str]:
        """
        Extract all media file paths from post element
        Returns list of relative paths like: media/posts/202210/17948813480239445.jpg
        """
        media_paths = []

        try:
            # Find all <a> tags with href containing "media/"
            links = post_element.find_all("a", href=True)
            for link in links:
                href = link.get("href", "")
                if href.startswith("media/") and href not in media_paths:
                    media_paths.append(href)

            # Find all <video> tags with src containing "media/"
            videos = post_element.find_all("video", src=True)
            for video in videos:
                src = video.get("src", "")
                # A video is usually listed twice: in the player and as a link
                if src.startswith("media/") and src not in media_paths:
                    media_paths.append(src)

        except Exception as e:
            self.log_message(
                "MEDIA_PATH_EXTRACT_ERROR",
                "Failed to extract media paths",
                str(e),
            )

        return media_paths

    def parse_html_file(self, html_path: Path, media_type: str) -> List[Dict]:
        """
        Parse an HTML file and extract post metadata
        Returns list of post dictionaries
        """
        posts = []

        try:
            with open(html_path, "r", encoding="utf-8") as f:
                soup = BeautifulSoup(f, "html.parser")

            # Find all post containers
            post_containers = soup.find_all(
                "div", class_="pam _3-95 _2ph- _a6-g uiBoxWhite noborder"
            )

            for idx, container in enumerate(post_containers):
                post_data: Dict[str, Any] = {"media_type": media_type}

                # Extract caption (optional)
                # New format uses <h2>, legacy format uses <div> with same class
                caption_elem = container.find("h2", class_="_3-95 _2pim _a6-h _a6-i")
                if not caption_elem:
                    caption_elem = container.find(
                        "div", class_="_3-95 _2pim _a6-h _a6-i"
                    )
                caption_text = caption_elem.get_text(strip=True) if caption_elem else ""
                post_data["caption"] = normalize_text(caption_text)

                # Extract timestamp
                timestamp_elem = container.find("div", class_="_3-94 _a6-o")
                if timestamp_elem:
                    timestamp_str = timestamp_elem.get_text(strip=True)
                    post_data["timestamp"] = self.parse_timestamp(timestamp_str)
                    post_data["timestamp_raw"] = timestamp_str
                else:
                    post_data["timestamp"] = None
                    post_data["timestamp_raw"] = None

                # Extract media paths
                media_paths = self.extract_media_paths(container)
                post_data["media_paths"] = media_paths

                # Extract GPS
                latitude, longitude = self.extract_gps(container)
                post_data["latitude"] = latitude
                post_data["longitude"] = longitude

                # Extract additional metadata
                additional = self.extract_additional_metadata(container)
                if additional:
                    post_data["additional_metadata"] = additional

                # Log constructed metadata
                posts.append(post_data)

        except Exception as e:
            self.log_message(
                "HTML_PARSE_ERROR",
                f"Failed to parse {html_path.name}",
                str(e),
            )
            logger.error("Failed to parse %s: %s", html_path.name, e)

        if posts:
            missing_ts = sum(1 for p in posts if not p.get("timestamp"))
            media_refs = sum(len(p.get("media_paths", [])) for p in posts)
            logger.debug(
                "Parsed %s: posts=%d media_refs=%d missing_timestamp=%d",
                html_path.name,
                len(posts),
                media_refs,
                missing_ts,
            )

        return posts

    def build_file_catalog(self) -> Dict[str, Path]:
        """
        Scan media directories and build catalog mapping filename -> full source path
        Returns: Dict[filename, source_path]

        Uses shared iter_media_files utility for consistent file scanning
        with automatic hidden file and banned pattern filtering.
        """
        catalog = {}

        if not self.media_source_dir.exists():
            return catalog

        logger.info("Scanning media directories...")

        # Use shared scanner for recursive media file scanning
        for file_path in iter_media_files(
            self.media_source_dir,
            banned_filter=self.banned_filter,
            skip_hidden=True,
            skip_overlays=False,  # Instagram doesn't have overlay concept
            skip_thumbnails=False,  # Instagram doesn't have thumbnail files
            recursive=True,
        ):
            # Map filename to source path
            catalog[file_path.name] = file_path
            self._media_paths.add(file_path)
            self.stats["total_media_files"] += 1

        logger.info("   Found %d media files", len(catalog))

        return catalog

    def copy_media_files(
        self, metadata: List[Dict], file_catalog: Dict[str, Path]
    ) -> None:
        """Hash media files and build metadata with source_path using hash_with_dedup."""

        logger.info("Collecting media files for copy...")

        # Phase 1: Collect all files to copy
        copy_tasks: List[CopyTask] = []
        # Track which post/media_path pairs map to which source paths
        post_file_map: Dict[Tuple[int, str], Optional[Path]] = {}
        matched_files = set()

        for post_idx, post in enumerate(metadata):
            media_paths = post.get("media_paths", [])

            for media_path in media_paths:
                # Extract filename from path
                filename = Path(media_path).name

                # Prefer the exact path: names can repeat in different folders
                source_path = self.export_path / media_path
                if source_path not in self._media_paths:
                    source_path = file_catalog.get(filename)

                if source_path is not None:
                    post_file_map[(post_idx, media_path)] = source_path
                    matched_files.add(source_path)

                    # Build context for this file
                    context = {
                        "_source_path": str(source_path),
                        "media_type": post.get("media_type"),
                        "caption": post.get("caption", ""),
                        "timestamp": post.get("timestamp"),
                        "latitude": post.get("latitude"),
                        "longitude": post.get("longitude"),
                        "media_path": media_path,
                    }

                    copy_tasks.append(
                        CopyTask(
                            source_path=source_path,
                            dest_filename=filename,
                            context=context,
                        )
                    )
                else:
                    post_file_map[(post_idx, media_path)] = None
                    self.log_message(
                        "MISSING_FILE",
                        f"File referenced in HTML not found: {filename}",
                        f"from path: {media_path}",
                    )
                    self.stats["missing_files"] += 1

                    # Track orphaned metadata
                    self.failure_tracker.add_orphaned_metadata(
                        metadata_entry={
                            "media_type": post.get("media_type"),
                            "media_path": media_path,
                            "caption": post.get("caption", ""),
                            "timestamp": post.get("timestamp"),
                        },
                        reason="Media file not found in filesystem",
                        context={
                            "expected_filename": filename,
                        },
                    )

        # Phase 2: Hash files with deduplication (no file copying)
        # Files will be copied directly from source to final output during processing
        logger.info("Hashing %d media files with deduplication...", len(copy_tasks))
        results = self.hash_with_dedup(copy_tasks)

        # Build a map from source_path to (dest_filename, source_path) for updating posts
        source_to_result: Dict[str, Tuple[str, str]] = {}

        for source_path, result in results.items():
            source_path_str = str(source_path)

            if result.is_duplicate:
                self.stats["duplicate_files"] += 1
            else:
                self.stats["media_copied"] += 1

            # Map this source path to the resulting (dest_filename, source_path)
            if source_path_str and result.dest_filename:
                source_to_result[source_path_str] = (
                    result.dest_filename,
                    str(result.source_path),
                )

        # Phase 3: Update posts with resulting filenames and source paths
        for post_idx, post in enumerate(metadata):
            media_paths = post.get("media_paths", [])
            media_entries = []

            for media_path in media_paths:
                source_path = post_file_map.get((post_idx, media_path))
                if source_path:
                    result_info = source_to_result.get(str(source_path))
                    if result_info:
                        dest_filename, src_path = result_info
                        media_entries.append(
                            {
                                "filename": dest_filename,
                                "source_path": src_path,
                            }
                        )

            # Update post with filenames and source paths (new format)
            post["media_files"] = [e["filename"] for e in media_entries]
            post["source_paths"] = {
                e["filename"]: e["source_path"] for e in media_entries
            }
            # Remove media_paths as it's no longer needed
            if "media_paths" in post:
                del post["media_paths"]

        # Report orphaned media files (media on disk but not referenced in HTML metadata)
        orphaned = (self._media_paths | set(file_catalog.values())) - matched_files
        self.stats["orphaned_media_files"] = len(orphaned)
        for source_path in sorted(orphaned):
            self.failure_tracker.add_orphaned_media(
                media_path=source_path,
                reason="No matching metadata found",
                context={
                    "original_location": str(source_path),
                },
            )
            self.log_message(
                "ORPHANED_MEDIA",
                "Media file on disk not referenced in any HTML metadata: "
                f"{source_path.name}",
            )

        logger.info("   Copied %d unique files", self.stats["media_copied"])
        logger.info("   Deduplicated %d duplicate files", self.stats["duplicate_files"])
        logger.info("   Missing files: %d", self.stats["missing_files"])
        logger.info("   Orphaned media files: %d", self.stats["orphaned_media_files"])

    def _process_single_html_file(
        self, html_tuple: Tuple[str, str]
    ) -> Tuple[str, List[Dict]]:
        """
        Process a single HTML file (used by multithreaded processing)

        Args:
            html_tuple: Tuple of (html_basename, media_type)

        Returns:
            Tuple of (media_type, list of posts)
        """
        html_basename, media_type = html_tuple
        html_path = self.html_dir / f"{html_basename}.html"

        if not html_path.exists():
            return (media_type, [])

        posts = self.parse_html_file(html_path, media_type)

        # Update statistics
        with self.stats_lock:
            if media_type not in self.stats["by_type"]:
                self.stats["by_type"][media_type] = {"posts": 0, "media_files": 0}

            self.stats["by_type"][media_type]["posts"] += len(posts)
            for post in posts:
                self.stats["by_type"][media_type]["media_files"] += len(
                    post.get("media_paths", [])
                )

        return (media_type, posts)

    def find_html_files(self) -> List[Tuple[str, str]]:
        """List the names of the HTML files with posts, and the type of each."""
        # Large accounts are split into numbered pages (posts_1.html, posts_2.html)
        html_files: List[Tuple[str, str]] = []
        for html_path in sorted(self.html_dir.glob("*.html")):
            stem = html_path.stem
            for basename, media_type in self.MEDIA_TYPES.items():
                name = re.sub(r"_\d+$", "", basename)
                if re.fullmatch(rf"{re.escape(name)}(_\d+)?", stem):
                    html_files.append((stem, media_type))
                    break
        return html_files

    def create_metadata(self, _file_catalog: Dict[str, Path]) -> List[Dict]:
        """
        Main processing: parse all HTML files and create metadata
        Returns list of all posts with metadata (multithreaded)

        Note: _file_catalog is accepted for API consistency but not used here.
        """
        all_posts = []

        logger.info("Processing HTML files (using %d threads)...", self.threads)

        html_files = self.find_html_files()

        def on_html_error(tid: Any, e: Exception) -> None:
            self.log_message(
                "HTML_PROCESSING_ERROR",
                f"Failed to process {tid}.html",
                str(e),
            )
            logger.error("Failed to process %s.html: %s", tid, e)

        # Process HTML files in parallel
        results = process_parallel_threaded(
            tasks=html_files,
            worker_fn=self._process_single_html_file,
            threads=self.threads,
            phase=PHASE_PREPROCESS,
            description="Parsing HTML files",
            task_id_fn=lambda t: t[0],  # html_basename
            on_error=on_html_error,
        )

        # Flatten results - each result is (basename, posts_list)
        for html_basename, posts in results:
            if posts:
                logger.debug(
                    "   Processed %s.html: %d posts", html_basename, len(posts)
                )
                all_posts.extend(posts)

        with self.stats_lock:
            self.stats["total_posts"] = len(all_posts)

        return all_posts

    def get_content_key(self) -> str:
        """Return the content key for Instagram Public Media metadata."""
        return "media"

    @staticmethod
    def get_platform() -> str:
        """Return the platform identifier for Instagram Public Media."""
        return "Instagram"

    @staticmethod
    def get_service() -> str:
        """Return the service identifier for Instagram Public Media."""
        return "public-media"

    def print_statistics(self) -> None:
        """Print processing statistics as a compact table."""
        stats = {
            "Posts processed": self.stats["total_posts"],
            "Media files found": self.stats["total_media_files"],
            "Files copied": self.stats["media_copied"],
            "Banned skipped": self.stats["banned_files_skipped"],
            "Missing files": self.stats["missing_files"],
            "Orphaned media files": self.stats["orphaned_media_files"],
        }
        # Add media type breakdown
        for media_type, type_stats in self.stats["by_type"].items():
            stats[f"{media_type}"] = type_stats["media_files"]
        print_preprocessing_stats("Preprocessing Stats", stats)

    def process_export(self) -> bool:
        """Platform-specific preprocessing logic.

        Processes all posts, matching media files to metadata
        and performing deduplication.

        Returns:
            True if preprocessing succeeded, False otherwise
        """
        # Build file catalog
        file_catalog = self.build_file_catalog()

        # Create metadata by parsing HTML files
        metadata = self.create_metadata(file_catalog)

        # Copy media files to output directory
        self.copy_media_files(metadata, file_catalog)

        # Save metadata
        self.save_metadata(
            metadata,
            extra_export_info={
                "total_posts": self.stats["total_posts"],
                "total_media_files": self.stats["media_copied"],
            },
        )

        return True
