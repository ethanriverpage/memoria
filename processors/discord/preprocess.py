#!/usr/bin/env python3
"""
Discord Export Preprocessor

Parses Discord data exports, downloads media attachments from CDN URLs,
and creates cleaned metadata for processing.

Discord exports are obtained via "Request My Data" in User Settings.
Only messages sent by the exporting user are included.

Instead of that, or as well, the folder can have JSON files of DiscordChatExporter.
These have what others sent too, and can have the files of the attachments.
"""

import json
import logging
import re
import shutil
import time
from pathlib import Path
from threading import Lock
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse, unquote

import requests

from common.detection import resolve_username, detect_from_dirname, DetectionResult
from common.files.scanner import iter_subdirs
from common.files.types import ALL_EXTENSIONS, UNSUPPORTED_EXTENSIONS
from common.output.logging import get_processor_logger
from common.output.progress import PHASE_PREPROCESS
from common.output.summary import print_preprocessing_stats
from common.preprocess.discord_chat_exporter import (
    DIRECT,
    DIRECT_GROUP,
    ChatExports,
    attachment_name,
    dicts,
    find_files,
    is_link,
    message_parts,
    normalize_username,
)
from common.processing import process_parallel_threaded
from common.text.parse import normalize_timestamp
from processors.preprocess_base import CopyTask, PreprocessorBase

# Standard logger for worker processes and exception logging
logger = logging.getLogger(__name__)
# Standardized processor logger for consistent output
log = get_processor_logger(__name__)


# Supported media extensions for Discord attachments
MEDIA_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".webp",  # Images
    ".mp4",
    ".webm",
    ".mov",  # Videos
    ".mp3",
    ".wav",
    ".ogg",
    ".flac",  # Audio
}


def extract_filename_from_url(url: str) -> str:
    """Extract original filename from Discord CDN URL.

    URL format: https://cdn.discordapp.com/attachments/{ch}/{att}/{filename}?...

    Args:
        url: Discord CDN attachment URL

    Returns:
        Original filename from the URL path
    """
    try:
        parsed = urlparse(url)
        path_parts = parsed.path.split("/")
        if path_parts:
            # URL decode the filename
            return unquote(path_parts[-1])
    except Exception:
        pass
    return "unknown"


def extract_attachment_id(url: str) -> Optional[str]:
    """Extract the ID of an attachment from its Discord CDN URL."""
    parts = urlparse(url).path.split("/")
    return parts[-2] if len(parts) > 1 and parts[-2].isdigit() else None


def is_media_file(filename: str) -> bool:
    """Check if filename has a supported media extension.

    Args:
        filename: Filename to check

    Returns:
        True if file has a media extension
    """
    ext = Path(filename).suffix.lower()
    return ext in MEDIA_EXTENSIONS


class DiscordPreprocessor(PreprocessorBase):
    """Preprocesses Discord export by downloading attachments and organizing metadata."""

    # Download configuration
    DOWNLOAD_TIMEOUT = 30  # seconds
    MAX_RETRIES = 3
    RETRY_BACKOFF = 2  # exponential backoff base

    def __init__(
        self,
        export_path: Path,
        output_dir: Optional[Path] = None,
        threads: Optional[int] = None,
        final_output_dir: Optional[Path] = None,
    ):
        """Initialize Discord preprocessor.

        Args:
            export_path: Path to Discord export directory
            output_dir: Output directory for processed files
            threads: Number of parallel threads for downloads
            final_output_dir: Final output directory for failure tracking
        """
        super().__init__(
            processor_name="Discord",
            export_path=export_path,
            output_dir=output_dir,
            threads=threads,
            final_output_dir=final_output_dir,
        )

        self.messages_dir = self.export_path / "Messages"
        self.servers_dir = self.export_path / "Servers"
        self.index_file = self.messages_dir / "index.json"

        # Downloads directory for downloaded attachments (non-canonical cache location)
        self.downloads_dir = self.output_dir / "downloads"

        # Additional lock for filename collision tracking
        self.filename_lock = Lock()

        # Track used filenames to avoid collisions
        self.used_filenames: Dict[str, int] = {}

        # No context merger needed - the processor combines the messages of a file

        # Statistics specific to this preprocessor (preserves shared keys from base)
        self.stats.update(
            {
                "total_channels": 0,
                "total_messages": 0,
                "messages_with_attachments": 0,
                "total_attachments": 0,
                "downloads_successful": 0,
                "downloads_failed": 0,
                "downloads_skipped": 0,  # Non-media files
                "banned_files_skipped": 0,
                "unique_files": 0,
                "duplicate_files": 0,
                "links_skipped": 0,  # Not downloaded by DiscordChatExporter
            }
        )

        # IDs of attachments whose file DiscordChatExporter downloaded
        self.local_attachments: Set[str] = set()

        # Channel index cache
        self.channel_index: Dict[str, str] = {}

        # Server index cache
        self.server_index: Dict[str, str] = {}

        # Export username (populated from cached detection)
        self.export_username: str = ""

    def validate_export(self) -> bool:
        """Validate that export directory has required Discord structure.

        Returns:
            True if valid Discord export, False otherwise
        """
        if not self.require_exists(self.export_path, label="Export path"):
            return False

        if find_files(self.export_path):
            return True

        if not self.require_exists(self.messages_dir, label="Messages directory"):
            return False

        if not self.require_exists(self.index_file, label="Messages index.json"):
            return False

        # Check for at least one channel folder (folders starting with 'c')
        if not self.require_any_dirs(
            self.messages_dir,
            label="channel",
            filter_fn=lambda d: d.name.startswith("c"),
        ):
            log.logger.error("No channel folders found in %s", self.messages_dir)
            return False

        return True

    def detect_username(self) -> DetectionResult:
        """Detect export username using available sources.

        Priority:
        1. Account/user.json - contains Discord username
        2. Directory name pattern (discord-username-YYYYMMDD)

        Returns:
            DetectionResult with username and source
        """

        def detect_from_user_json(path: Path) -> Optional[str]:
            """Extract username from Account/user.json."""
            user_file = path / "Account" / "user.json"
            if not user_file.exists():
                return None
            try:
                with open(user_file, "r", encoding="utf-8") as f:
                    # Read first part of potentially large JSON
                    content = f.read(4096)
                    # Parse just enough to get username
                    data = json.loads(content.split('"settings"')[0] + "}")
                    return data.get("username")
            except (json.JSONDecodeError, KeyError, IndexError):
                # Fallback: try full parse
                try:
                    with open(user_file, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        return data.get("username")
                except Exception:
                    return None

        def detect_from_dirname_discord(path: Path) -> Optional[str]:
            """Extract username from directory name."""
            return detect_from_dirname(path, "discord")

        return resolve_username(
            self.export_path,
            [
                ("user.json", detect_from_user_json),
                ("dirname", detect_from_dirname_discord),
            ],
        )

    def load_channel_index(self) -> Dict[str, str]:
        """Load Messages/index.json mapping channel IDs to names.

        Returns:
            Dict mapping channel_id -> channel description
        """
        try:
            with open(self.index_file, "r", encoding="utf-8") as f:
                self.channel_index = json.load(f)
            log.loaded_mappings(len(self.channel_index), "channel")
            return self.channel_index
        except Exception as e:
            log.logger.error("Failed to load channel index: %s", e)
            return {}

    def load_server_index(self) -> Dict[str, str]:
        """Load Servers/index.json mapping server IDs to names.

        Returns:
            Dict mapping server_id -> server name
        """
        server_index_file = self.servers_dir / "index.json"
        if not server_index_file.exists():
            return {}

        try:
            with open(server_index_file, "r", encoding="utf-8") as f:
                self.server_index = json.load(f)
            log.loaded_mappings(len(self.server_index), "server")
            return self.server_index
        except Exception as e:
            log.logger.warning("Failed to load server index: %s", e)
            return {}

    def parse_channel_json(self, channel_dir: Path) -> Optional[Dict]:
        """Parse channel.json to extract channel context.

        Args:
            channel_dir: Path to channel directory (Messages/c{id}/)

        Returns:
            Channel metadata dict or None if parsing fails
        """
        channel_file = channel_dir / "channel.json"
        if not channel_file.exists():
            return None

        try:
            with open(channel_file, "r", encoding="utf-8") as f:
                channel_data = json.load(f)

            channel_id = channel_data.get(
                "id", channel_dir.name[1:]
            )  # Strip 'c' prefix
            channel_type = channel_data.get("type", "UNKNOWN")

            # Determine conversation type and title
            if channel_type == "DM":
                conv_type = "dm"
                # Try to get title from index
                title = self.channel_index.get(channel_id, "Direct Message")
                guild_name = None
            elif channel_type == "GROUP_DM":
                conv_type = "group_dm"
                title = self.channel_index.get(channel_id, "Group DM")
                guild_name = None
            elif channel_type in ("GUILD_TEXT", "PUBLIC_THREAD", "PRIVATE_THREAD"):
                conv_type = "server"
                channel_name = channel_data.get("name", "unknown")
                guild_info = channel_data.get("guild", {})
                guild_name = guild_info.get("name")
                if guild_name:
                    title = f"{channel_name} in {guild_name}"
                else:
                    title = channel_name
            else:
                conv_type = "unknown"
                title = self.channel_index.get(channel_id, "Unknown Channel")
                guild_name = None

            return {
                "id": channel_id,
                "type": conv_type,
                "title": title,
                "guild_name": guild_name,
                "raw_type": channel_type,
            }

        except Exception as e:
            log.parse_error(str(channel_dir / "channel.json"), e)
            return None

    def parse_messages_json(self, channel_dir: Path) -> List[Dict]:
        """Parse messages.json to extract messages with attachments.

        Args:
            channel_dir: Path to channel directory

        Returns:
            List of message dicts with attachment info
        """
        messages_file = channel_dir / "messages.json"
        if not messages_file.exists():
            return []

        try:
            with open(messages_file, "r", encoding="utf-8") as f:
                messages = json.load(f)

            if not isinstance(messages, list):
                raise ValueError("messages.json is not a list")

            return messages

        except Exception as e:
            log.parse_error(str(channel_dir / "messages.json"), e)
            # Its attachments are only links, so there is no file that could be missed
            self.failure_tracker.add_export_failure(
                reason="channel_unreadable",
                error_details=str(e),
                context={"channel": channel_dir.name},
            )
            return []

    def generate_unique_filename(self, original_filename: str, message_id: int) -> str:
        """Generate a unique filename for downloaded attachment.

        Uses message ID to ensure uniqueness across channels.

        Args:
            original_filename: Original filename from URL
            message_id: Discord message snowflake ID

        Returns:
            Unique filename for the attachment
        """
        with self.filename_lock:
            # Create base filename with message ID prefix for uniqueness
            base_name = Path(original_filename).stem
            ext = Path(original_filename).suffix.lower()

            # Sanitize filename
            base_name = re.sub(r'[<>:"/\\|?*]', "_", base_name)

            # Truncate base_name to prevent overly long filenames
            # Reserve space for message_id (max 20 chars), underscore, extension, and counter
            max_base_len = 150
            if len(base_name) > max_base_len:
                base_name = base_name[:max_base_len]

            # Create filename with message ID
            filename = f"{message_id}_{base_name}{ext}"

            # Handle duplicates (same message with multiple attachments)
            original = filename
            while filename in self.used_filenames:
                self.used_filenames[original] += 1
                count = self.used_filenames[original]
                filename = f"{message_id}_{base_name}_{count}{ext}"
            self.used_filenames[filename] = 0

            return filename

    def download_attachment(
        self, url: str, output_path: Path
    ) -> Tuple[bool, Optional[str]]:
        """Download single attachment with retry logic.

        Args:
            url: Discord CDN URL
            output_path: Path to save downloaded file

        Returns:
            Tuple of (success, error_message)
        """
        # Support offline test fixtures via file:// URLs
        try:
            parsed = urlparse(url)
            if parsed.scheme == "file":
                source_path = Path(unquote(parsed.path))
                if not source_path.exists():
                    return False, f"Local file not found: {source_path}"

                output_path.parent.mkdir(parents=True, exist_ok=True)
                with open(source_path, "rb") as src, open(output_path, "wb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
                return True, None
        except Exception as e:
            return False, f"Local file URL error: {e}"

        error_msg = "Max retries exceeded"
        for attempt in range(self.MAX_RETRIES):
            try:
                response = requests.get(
                    url,
                    timeout=self.DOWNLOAD_TIMEOUT,
                    stream=True,
                    headers={
                        "User-Agent": "Mozilla/5.0 (compatible; DiscordExportProcessor/1.0)"
                    },
                )
                response.raise_for_status()

                # Ensure parent directory exists
                output_path.parent.mkdir(parents=True, exist_ok=True)

                # Write file in chunks
                with open(output_path, "wb") as f:
                    for chunk in response.iter_content(chunk_size=8192):
                        f.write(chunk)

                return True, None

            except requests.exceptions.HTTPError as e:
                if e.response.status_code == 404:
                    return False, "File not found (404) - URL may have expired"
                elif e.response.status_code == 403:
                    return False, "Access denied (403) - URL may have expired"
                error_msg = f"HTTP {e.response.status_code}"
            except requests.exceptions.Timeout:
                error_msg = "Request timed out"
            except requests.exceptions.ConnectionError:
                error_msg = "Connection error"
            except requests.exceptions.RequestException as e:
                error_msg = str(e)
            except Exception as e:
                error_msg = f"Unexpected error: {e}"

            # Retry with exponential backoff
            if attempt < self.MAX_RETRIES - 1:
                sleep_time = self.RETRY_BACKOFF**attempt
                time.sleep(sleep_time)

        return False, error_msg

    def _download_single_attachment(self, args: Tuple[str, str, int, str, str]) -> Dict:
        """Worker function to download a single attachment.

        Downloads the file, then uses register_downloaded_file() for deduplication.

        Args:
            args: Tuple of (url, channel_id, message_id, timestamp, content)

        Returns:
            Result dict with download status, metadata, and deduplication info
        """
        url, channel_id, message_id, timestamp, content = args

        # Extract original filename
        original_filename = extract_filename_from_url(url)

        # Check if this is a media file
        if not is_media_file(original_filename):
            with self.stats_lock:
                self.stats["downloads_skipped"] += 1
            suffix = Path(original_filename).suffix.lower()
            if suffix in ALL_EXTENSIONS | UNSUPPORTED_EXTENSIONS:
                self.failure_tracker.add_orphaned_metadata(
                    metadata_entry={
                        "channel_id": channel_id,
                        "message_id": message_id,
                        "filename": original_filename,
                    },
                    reason="Attachment has an unsupported file type",
                    context={"timestamp": timestamp},
                )
            return {
                "success": False,
                "skipped": True,
                "url": url,
                "reason": "Non-media file",
            }

        # Check if file is banned
        if self.banned_filter.is_banned(Path(original_filename)):
            with self.stats_lock:
                self.stats["banned_files_skipped"] += 1
            self.log_message(
                "BANNED_FILE",
                f"Skipping banned file: {original_filename}",
            )
            return {
                "success": False,
                "skipped": True,
                "url": url,
                "reason": "Banned file pattern",
            }

        # Generate unique filename
        output_filename = self.generate_unique_filename(original_filename, message_id)
        output_path = self.downloads_dir / output_filename

        # Download the file
        success, error_msg = self.download_attachment(url, output_path)

        if not success:
            with self.stats_lock:
                self.stats["downloads_failed"] += 1
            self.log_message(
                "DOWNLOAD_FAILED",
                f"Failed to download: {original_filename}",
                f"URL: {url[:100]}..., Error: {error_msg}",
            )
            self.failure_tracker.add_orphaned_metadata(
                metadata_entry={
                    "channel_id": channel_id,
                    "message_id": message_id,
                    "url": url,
                    "filename": original_filename,
                },
                reason=f"Download failed: {error_msg}",
                context={
                    "timestamp": timestamp,
                    "content": content[:100] if content else "",
                },
            )
            return {
                "success": False,
                "skipped": False,
                "url": url,
                "error": error_msg,
            }

        # File downloaded successfully - use register_downloaded_file for dedup
        context = {
            "channel_id": channel_id,
            "message_id": message_id,
            "timestamp": timestamp,
            "content": content,
        }

        result = self.register_downloaded_file(
            file_path=output_path,
            dest_filename=output_filename,
            context=context,
        )

        # Update stats
        with self.stats_lock:
            self.stats["downloads_successful"] += 1
            if result.is_duplicate:
                self.stats["duplicate_files"] += 1
            else:
                self.stats["unique_files"] += 1

        return {
            "success": True,
            "url": url,
            "filename": result.dest_filename,
            "source_path": str(result.primary_source),
            "original_filename": original_filename,
            "channel_id": channel_id,
            "message_id": message_id,
            "timestamp": timestamp,
            "content": content,
            "is_duplicate": result.is_duplicate,
            "content_hash": result.content_hash,
        }

    def scan_channels(self) -> List[Path]:
        """Scan Messages directory for channel folders.

        Returns:
            List of channel directory paths

        Uses shared iter_subdirs utility for consistent directory scanning.
        """
        channels = []

        # Filter for directories starting with 'c' (channel folders)
        for channel_dir in iter_subdirs(
            self.messages_dir,
            banned_filter=self.banned_filter,
            skip_hidden=True,
            sorted_=True,
            filter_fn=lambda d: d.name.startswith("c"),
        ):
            # Validate channel has messages.json
            if (channel_dir / "messages.json").exists():
                channels.append(channel_dir)
            else:
                self.failure_tracker.add_export_failure(
                    reason="channel_unreadable",
                    error_details="messages.json is missing",
                    context={"channel": channel_dir.name},
                )

        return channels

    def build_channel_metadata(
        self, channel_dirs: List[Path]
    ) -> Tuple[Dict, List[Tuple[str, str, int, str, str]]]:
        """Build metadata structure and collect attachment download tasks.

        Args:
            channel_dirs: List of channel directory paths

        Returns:
            Tuple of (conversations dict, list of download task tuples)
        """
        # Use cached detection result from the run() pipeline
        # Note: detection.username is guaranteed non-None by invariant enforcement in run()
        detection = self.ensure_detection_result()
        assert detection.username is not None
        self.export_username = detection.username

        # Build just the conversations structure - export_info is handled by save_metadata
        conversations: Dict[str, Any] = {}

        download_tasks = []

        for channel_dir in channel_dirs:
            with self.stats_lock:
                self.stats["total_channels"] += 1

            # Parse channel context
            channel_info = self.parse_channel_json(channel_dir)
            if not channel_info:
                # Fallback: use directory name
                channel_id = channel_dir.name[1:]  # Strip 'c' prefix
                channel_info = {
                    "id": channel_id,
                    "type": "unknown",
                    "title": self.channel_index.get(channel_id, "Unknown Channel"),
                    "guild_name": None,
                }

            channel_id = channel_info["id"]

            # Parse messages
            messages = self.parse_messages_json(channel_dir)
            with self.stats_lock:
                self.stats["total_messages"] += len(messages)

            # Process messages with attachments
            channel_messages = []
            for msg in messages:
                msg_id = msg.get("ID")
                timestamp = msg.get("Timestamp", "")
                content = msg.get("Contents", "")
                attachments_str = msg.get("Attachments", "")

                # Skip messages without attachments
                if not attachments_str:
                    continue

                with self.stats_lock:
                    self.stats["messages_with_attachments"] += 1

                # Split multiple attachments (space-separated)
                attachment_urls = [
                    url.strip()
                    for url in attachments_str.split(" ")
                    if url.strip()
                    and urlparse(url.strip()).scheme in ("http", "https", "file")
                    and extract_attachment_id(url) not in self.local_attachments
                ]

                with self.stats_lock:
                    self.stats["total_attachments"] += len(attachment_urls)

                # Create download tasks for each attachment
                for url in attachment_urls:
                    download_tasks.append((url, channel_id, msg_id, timestamp, content))

                # Create message entry (will be populated with filenames after download)
                # Convert timestamp to canonical ISO 8601 format
                canonical_ts = ""
                if timestamp:
                    canonical_ts = normalize_timestamp(timestamp) or ""
                channel_messages.append(
                    {
                        "id": msg_id,
                        "sender": "me",  # A data package has nothing from others
                        "timestamp": canonical_ts,
                        "content": content,
                        "original_urls": attachment_urls,
                        "media_files": [],  # Populated after download
                    }
                )

            # Only add channel if it has messages with attachments
            if channel_messages:
                conversations[channel_id] = {
                    "type": channel_info["type"],
                    "title": channel_info["title"],
                    "guild_name": channel_info.get("guild_name"),
                    "message_count": len(channel_messages),
                    "messages": channel_messages,
                }

        return conversations, download_tasks

    def download_all_attachments(
        self, download_tasks: List[Tuple[str, str, int, str, str]]
    ) -> Dict[Tuple[str, int], Dict[str, Any]]:
        """Download all attachments in parallel.

        Args:
            download_tasks: List of (url, channel_id, message_id, timestamp, content) tuples

        Returns:
            Dict mapping (channel_id, message_id) -> list of downloaded filenames
        """
        if not download_tasks:
            return {}

        # Create downloads directory
        self.downloads_dir.mkdir(parents=True, exist_ok=True)

        log.downloading(len(download_tasks), "attachments")

        # Download attachments in parallel
        results = process_parallel_threaded(
            tasks=download_tasks,
            worker_fn=self._download_single_attachment,
            threads=self.threads,
            phase=PHASE_PREPROCESS,
            description="Downloading attachments",
        )

        # Build message_files dict from successful results
        # Each value is a dict with 'filenames' (list) and 'source_paths' (dict)
        message_files: Dict[Tuple[str, int], Dict[str, Any]] = {}
        for result in results:
            if result.get("success"):
                key = (result["channel_id"], result["message_id"])
                if key not in message_files:
                    message_files[key] = {"filenames": [], "source_paths": {}}
                message_files[key]["filenames"].append(result["filename"])
                message_files[key]["source_paths"][result["filename"]] = result[
                    "source_path"
                ]

        return message_files

    def update_conversations_with_downloads(
        self,
        conversations: Dict[str, Any],
        message_files: Dict[Tuple[str, int], Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Update conversations with downloaded filenames and source paths.

        Args:
            conversations: Conversations dict to update
            message_files: Dict mapping (channel_id, message_id) -> {filenames, source_paths}

        Returns:
            Updated conversations dict
        """
        for channel_id, conv_data in conversations.items():
            for message in conv_data["messages"]:
                msg_id = message["id"]
                key = (channel_id, msg_id)

                if key in message_files:
                    message["media_files"] = message_files[key]["filenames"]
                    message["source_paths"] = message_files[key]["source_paths"]
                else:
                    # No files downloaded for this message
                    message["media_files"] = []
                    message["source_paths"] = {}

        # Remove messages with no downloaded files
        for channel_id in list(conversations.keys()):
            conv_data = conversations[channel_id]
            conv_data["messages"] = [
                msg for msg in conv_data["messages"] if msg["media_files"]
            ]
            conv_data["message_count"] = len(conv_data["messages"])

            # Remove empty conversations
            if not conv_data["messages"]:
                del conversations[channel_id]

        return conversations

    def read_chat_exports(self) -> Dict[str, Any]:
        """Read the files of DiscordChatExporter.

        Attachments that are only links are counted, but not downloaded: the links
        expire, and the tool can download the files itself.

        Returns:
            The conversations that have files, in the form of metadata.json

        Raises:
            ValueError: If the files can't be used. The message is meant for the user
        """
        owner = self.detect_username().username
        exports = ChatExports(
            self.export_path, normalize_username(owner) if owner else None
        )
        conversations: Dict[str, Any] = {}
        # A chat can be in several files. By the IDs of the channel and the message
        messages: Dict[Tuple[str, str], Dict[str, Any]] = {}
        # The same, and the ID of the attachment
        attachments: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
        paths: Dict[Tuple[str, str, str], Path] = {}

        for data in exports.read():
            channel_id = str(data["channel"]["id"])
            if channel_id not in conversations:
                conversations[channel_id] = self._describe_channel(data, exports)
            for item in dicts(data.get("messages")):
                try:
                    message = self._parse_chat_message(item, exports)
                except (KeyError, TypeError, AttributeError) as e:
                    log.logger.warning(
                        "Failed to parse a Discord message: %s", type(e).__name__
                    )
                    continue
                messages.setdefault((channel_id, message["id"]), message)
                for part in message_parts(item):
                    for attachment in dicts(part.get("attachments")):
                        key = (channel_id, message["id"], str(attachment.get("id")))
                        attachments.setdefault(key, attachment)
                        # Another export of the chat may have the file
                        path = exports.find_attachment(attachment)
                        if path:
                            paths.setdefault(key, path)

        self.stats["total_channels"] += len(conversations)
        self.stats["total_messages"] += len(messages)
        self.stats["messages_with_attachments"] += len({k[:2] for k in attachments})
        self.stats["total_attachments"] += len(attachments)

        tasks: Dict[Tuple[str, str, str], CopyTask] = {}
        for key, attachment in attachments.items():
            name = attachment_name(attachment)
            path = paths.get(key)
            if not is_media_file(name):
                self.stats["downloads_skipped"] += 1
            elif self.banned_filter.is_banned(Path(name)):
                self.stats["banned_files_skipped"] += 1
            elif path:
                unique_name = self.generate_unique_filename(name, key[1])
                tasks[key] = CopyTask(path, unique_name)
                self.local_attachments.add(key[2])
            elif is_link(attachment):
                self.stats["links_skipped"] += 1
            else:
                self.stats["files_missing"] += 1
                self.failure_tracker.add_orphaned_metadata(
                    {"channel_id": key[0], "message_id": key[1], "filename": name},
                    reason="Attachment file not found in filesystem",
                )

        results = self.hash_with_dedup(list(tasks.values()))
        for key, task in tasks.items():
            result = results[task.source_path]
            source_paths = messages[key[:2]]["source_paths"]
            source_paths[result.dest_filename] = str(result.primary_source)
        unique = len({result.dest_filename for result in results.values()})
        self.stats["unique_files"] += unique
        self.stats["duplicate_files"] += len(tasks) - unique

        for (channel_id, _), message in messages.items():
            if message["source_paths"]:
                message["media_files"] = list(message["source_paths"])
                conversations[channel_id]["messages"].append(message)
        for conversation in conversations.values():
            conversation["message_count"] = len(conversation["messages"])

        links = self.stats["links_skipped"]
        if links:
            log.logger.warning(
                "Skipped %d photos, videos or audio files that are only links. Export "
                'these chats again with "Download assets" turned on to get them.',
                links,
            )
        return {id: c for id, c in conversations.items() if c["messages"]}

    @staticmethod
    def _describe_channel(data: Dict[str, Any], exports: ChatExports) -> Dict[str, Any]:
        """Describe a channel in the way that a data package does."""
        channel = data["channel"]
        name = channel.get("name")
        guild_name = None
        if channel.get("type") == DIRECT:
            conv_type = "dm"
            # Without a message of theirs, only the display name is known
            partner = exports.partners.get(str(channel["id"]))
            title = f"Direct Message with {partner['name'] if partner else name}"
        elif channel.get("type") == DIRECT_GROUP:
            conv_type = "group_dm"
            title = name or "Group DM"
        else:
            conv_type = "server"
            guild_name = (data.get("guild") or {}).get("name")
            title = name or "unknown"
            if guild_name:
                title = f"{title} in {guild_name}"
        return {
            "type": conv_type,
            "title": title,
            "guild_name": guild_name,
            "messages": [],
        }

    @staticmethod
    def _parse_chat_message(
        item: Dict[str, Any], exports: ChatExports
    ) -> Dict[str, Any]:
        """Describe a message in the way that metadata.json has it, without its files."""
        author = item["author"]
        is_owner = exports.identify(author) == exports.owner
        texts = [part.get("content") for part in message_parts(item)]
        return {
            "id": str(item["id"]),
            "sender": "me" if is_owner else str(author["name"]),
            "timestamp": normalize_timestamp(item.get("timestamp")) or "",
            "content": "\n".join(text for text in texts if text),
            "media_files": [],
            "source_paths": {},
        }

    def get_content_key(self) -> str:
        """Return the content key for Discord metadata."""
        return "conversations"

    @staticmethod
    def get_platform() -> str:
        """Return the platform identifier for Discord."""
        return "Discord"

    @staticmethod
    def get_service() -> None:
        """Return the service identifier for Discord (single-service platform)."""
        return None

    def print_statistics(self) -> None:
        """Print processing statistics as a compact table."""
        stats = {
            "Channels processed": self.stats["total_channels"],
            "Messages scanned": self.stats["total_messages"],
            "With attachments": self.stats["messages_with_attachments"],
            "Attachments found": self.stats["total_attachments"],
            "Downloads OK": self.stats["downloads_successful"],
            "Downloads failed": self.stats["downloads_failed"],
            "Skipped (non-media)": self.stats["downloads_skipped"],
            "Skipped (only links)": self.stats["links_skipped"],
            "Missing files": self.stats["files_missing"],
            "Unique files": self.stats["unique_files"],
            "Duplicates avoided": self.stats["duplicate_files"],
            "Banned skipped": self.stats["banned_files_skipped"],
        }
        print_preprocessing_stats("Preprocessing Stats", stats)

    def process_export(self) -> bool:
        """Platform-specific preprocessing logic.

        Downloads Discord attachments and organizes metadata.

        Returns:
            True if processing succeeded, False otherwise
        """
        # First, as files that are there already don't have to be downloaded
        conversations: Dict[str, Any] = {}
        if find_files(self.export_path):
            log.logger.info("Reading the files of DiscordChatExporter...")
            conversations = self.read_chat_exports()

        if self.index_file.exists():
            for channel_id, found in self.read_data_package().items():
                known = conversations.setdefault(channel_id, found)
                if known is not found:
                    known["messages"].extend(found["messages"])
                    known["message_count"] = len(known["messages"])

        # Save metadata
        self.save_metadata(
            conversations,
            extra_export_info={
                "total_channels": self.stats["total_channels"],
                "total_attachments": self.stats["total_attachments"],
                "downloads_successful": self.stats["downloads_successful"],
                "downloads_failed": self.stats["downloads_failed"],
                "links_skipped": self.stats["links_skipped"],
                "unique_files": self.stats["unique_files"],
                "duplicate_files": self.stats["duplicate_files"],
            },
        )

        return True

    def read_data_package(self) -> Dict[str, Any]:
        """Read a data package from Discord, and download its attachments.

        Returns:
            The conversations that have files, in the form of metadata.json
        """
        # Load indexes
        self.load_channel_index()
        self.load_server_index()

        # Scan channel directories
        log.logger.info("Scanning channel directories...")
        channel_dirs = self.scan_channels()
        log.found_items(len(channel_dirs), "channels with messages")

        # Build conversations structure and collect download tasks
        log.parsing("messages")
        conversations, download_tasks = self.build_channel_metadata(channel_dirs)

        # Download attachments
        message_files = self.download_all_attachments(download_tasks)

        # Update conversations with downloaded filenames
        return self.update_conversations_with_downloads(conversations, message_files)
