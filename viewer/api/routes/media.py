"""Media serving endpoints for attachments and contact photos."""

import hashlib
import logging
import mimetypes
import sqlite3
import subprocess
import tempfile
import threading
from io import BytesIO
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from PIL import Image, ImageOps
import pillow_heif

from viewer.db import get_connection, get_transaction
from viewer.api.utils.http import content_disposition
from viewer.playable import UNPLAYABLE, ConversionError, make_playable
from viewer.processed import ProcessedFile, find_processed

# Register HEIF opener with Pillow
pillow_heif.register_heif_opener()

logger = logging.getLogger(__name__)

# Thumbnail settings
THUMBNAIL_SIZE = (300, 300)  # Max dimensions for thumbnails
THUMBNAIL_QUALITY = 85  # JPEG quality for thumbnails

router = APIRouter()

# A gallery page asks for many thumbnails at once: keep that from taking all CPUs
_ffmpeg_slots = threading.Semaphore(3)

# Audio formats that need conversion for browser playback
AUDIO_FORMATS_NEED_CONVERSION = {
    'audio/x-caf',      # Core Audio Format (iMessage voice messages)
    'audio/caf',
    'audio/x-aiff',     # AIFF format
    'audio/aiff',
}


# =============================================================================
# ATTACHMENT ENDPOINTS
# =============================================================================

@router.get("/api/media/attachments/{attachment_id}")
def get_attachment(attachment_id: str):
    """Serve the processed version of an attachment, or else the original."""
    
    with get_connection() as conn:
        _, row = _find_file(
            conn, attachment_id, "source_path, mime_type, original_filename, checksum"
        )
        processed = _find_processed(conn, row)
    
    if processed:
        path = Path(processed.path)
        name = Path(row['original_filename'] or path.name).stem + path.suffix
        response = serve_file(path, _processed_mime_type(path, row['mime_type']), name)
        if response:
            return response
    
    # source_path stores the absolute path to the file in the export directory
    if row['source_path']:
        file_path = Path(row['source_path'])
        if file_path.is_file():
            mime_type = row['mime_type'] or guess_mime_type(file_path)
            name = row['original_filename'] or file_path.name
            response = serve_file(file_path, mime_type, name)
            # Some players know formats that browsers don't
            return response or FileResponse(
                path=str(file_path), media_type=mime_type, filename=name
            )
    
    raise HTTPException(
        status_code=404,
        detail={
            "error": {
                "code": "MEDIA_NOT_FOUND",
                "message": "Media file not found on disk",
                "details": {"path": row['source_path']}
            }
        }
    )


@router.get("/api/media/attachments/{attachment_id}/thumbnail")
def get_attachment_thumbnail(attachment_id: str):
    """Serve attachment thumbnail from database BLOB, generating on-demand if needed."""
    
    with get_connection() as conn:
        table, row = _find_file(
            conn, attachment_id, "thumbnail_data, mime_type, source_path, checksum"
        )
        processed = None if row['thumbnail_data'] else _find_processed(conn, row)
        
    # Generating can take seconds, so the connection is already back in the pool
    thumbnail_data = row['thumbnail_data']
    if not thumbnail_data:
        thumbnail_data = processed and make_thumbnail(
            Path(processed.path),
            _processed_mime_type(Path(processed.path), row['mime_type']),
        )
        if not thumbnail_data:
            thumbnail_data = _generate_thumbnail(row['source_path'], row['mime_type'])
        with get_transaction() as conn:
            conn.execute(
                f"UPDATE {table} SET thumbnail_data = ? WHERE id = ?",
                (thumbnail_data, attachment_id)
            )
    
    return Response(
        content=thumbnail_data,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=31536000, immutable"}
    )


# =============================================================================
# CONTACT PHOTO ENDPOINTS
# =============================================================================

@router.get("/api/media/contacts/{contact_id}/photo")
def get_contact_photo(contact_id: str, request: Request):
    """Serve contact photo from database BLOB."""
    
    with get_connection() as conn:
        row = conn.execute(
            "SELECT photo_data FROM contacts WHERE id = ?",
            (contact_id,)
        ).fetchone()
        
        if not row or not row['photo_data']:
            raise HTTPException(
                status_code=404,
                detail={
                    "error": {
                        "code": "PHOTO_NOT_FOUND",
                        "message": "Contact has no photo",
                        "details": {}
                    }
                }
            )
        
        return _photo_response(row['photo_data'], request)


# =============================================================================
# CONVERSATION PHOTO ENDPOINTS
# =============================================================================

@router.get("/api/media/conversations/{conversation_id}/photo")
def get_conversation_photo(conversation_id: str, request: Request):
    """Serve group chat photo from database BLOB."""
    
    with get_connection() as conn:
        row = conn.execute(
            "SELECT photo_data FROM conversations WHERE id = ?",
            (conversation_id,)
        ).fetchone()
        
        if not row or not row['photo_data']:
            raise HTTPException(
                status_code=404,
                detail={
                    "error": {
                        "code": "PHOTO_NOT_FOUND",
                        "message": "Conversation has no photo",
                        "details": {}
                    }
                }
            )
        
        return _photo_response(row['photo_data'], request)


# =============================================================================
# HELPERS
# =============================================================================

def _find_file(
    conn: sqlite3.Connection, attachment_id: str, columns: str
) -> tuple[str, sqlite3.Row]:
    """
    Look up an attachment, or a photo or video without a message.
    
    Returns:
        The table that it is in, and the columns with its platform
    
    Raises:
        HTTPException: 404 if there is none with this ID
    """
    platforms = {
        "attachments": "(SELECT platform FROM messages WHERE id = message_id)",
        "media_items": "platform",
    }
    for table, platform in platforms.items():
        row = conn.execute(
            f"SELECT {columns}, {platform} AS platform FROM {table} WHERE id = ?",
            (attachment_id,),
        ).fetchone()
        if row:
            return table, row
    raise HTTPException(
        status_code=404,
        detail={
            "error": {
                "code": "ATTACHMENT_NOT_FOUND",
                "message": f"Attachment {attachment_id} not found",
                "details": {}
            }
        }
    )


def _find_processed(
    conn: sqlite3.Connection, row: sqlite3.Row
) -> Optional[ProcessedFile]:
    """Return the processed version of a file from _find_file(), if it is there."""
    key = (row['platform'], row['checksum'])
    return find_processed(conn, [key], must_exist=True).get(key)


def _processed_mime_type(path: Path, original: Optional[str]) -> str:
    """Return the MIME type of a processed file. Its extension can be another one."""
    mime_type = guess_mime_type(path)
    # These two are the same to browsers, but some only accept one of the names
    if mime_type == 'video/quicktime' and original == 'video/mp4':
        return original
    return mime_type


def serve_file(path: Path, mime_type: str, name: str) -> Optional[Response]:
    """Serve a file in a format that browsers know. None if that isn't possible."""
    # Convert HEIC/HEIF images to JPEG for browser compatibility
    if mime_type in ('image/heic', 'image/heif'):
        return _convert_heic_to_jpeg(path)
    
    # Convert CAF/AIFF audio to AAC for browser compatibility
    if mime_type in AUDIO_FORMATS_NEED_CONVERSION or path.suffix.lower() == '.caf':
        return _convert_audio_to_aac(path)
    
    if path.suffix.lower() in UNPLAYABLE:
        try:
            path = make_playable(path)
        except ConversionError as e:
            logger.warning(f"Failed to convert {path.name}: {e}")
            return None
        mime_type, name = 'video/mp4', f"{Path(name).stem}.mp4"
    return FileResponse(path=str(path), media_type=mime_type, filename=name)


def guess_mime_type(file_path: Path) -> str:
    """Guess MIME type from file extension when database doesn't have it."""
    extension_map = {
        '.caf': 'audio/x-caf',
        '.aiff': 'audio/x-aiff',
        '.aif': 'audio/x-aiff',
        '.m4a': 'audio/x-m4a',
        '.mp3': 'audio/mpeg',
        '.wav': 'audio/x-wav',
        '.heic': 'image/heic',
        '.heif': 'image/heif',
        '.mkv': 'video/x-matroska',  # Not every system knows it
    }
    mime_type = extension_map.get(file_path.suffix.lower())
    if mime_type:
        return mime_type
    guessed, _ = mimetypes.guess_type(str(file_path))
    return guessed or 'application/octet-stream'


def _photo_response(photo_data: bytes, request: Request) -> Response:
    """Serve a photo that can be replaced, so browsers must check for a new one."""
    etag = f'"{hashlib.sha256(photo_data).hexdigest()[:32]}"'
    headers = {"Cache-Control": "no-cache", "ETag": etag}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    
    try:
        with Image.open(BytesIO(photo_data)) as image:
            media_type = Image.MIME.get(image.format, "image/jpeg")
    except Exception:
        media_type = "image/jpeg"
    return Response(content=photo_data, media_type=media_type, headers=headers)


def _to_rgb(image: Image.Image) -> Image.Image:
    """Turn an image upright and put transparent parts on white, as JPEG needs."""
    image = ImageOps.exif_transpose(image)
    if image.mode in ('RGBA', 'LA', 'PA') or 'transparency' in image.info:
        image = image.convert('RGBA')
        background = Image.new('RGB', image.size, (255, 255, 255))
        background.paste(image, mask=image.getchannel('A'))
        return background
    return image.convert('RGB')


def _convert_heic_to_jpeg(file_path: Path) -> Response:
    """Convert a HEIC/HEIF image to JPEG for browser compatibility."""
    try:
        buffer = BytesIO()
        with Image.open(file_path) as image:
            _to_rgb(image).save(buffer, format='JPEG', quality=90)
    except Exception as e:
        logger.warning(f"Failed to convert {file_path.name}: {e}")
        # Some browsers can show the original
        return FileResponse(
            path=str(file_path),
            media_type='image/heic',
            filename=file_path.name,
            content_disposition_type='inline',
        )
    
    return Response(
        content=buffer.getvalue(),
        media_type='image/jpeg',
        headers={
            'Content-Disposition': content_disposition(f'{file_path.stem}.jpg', 'inline'),
            # Cache converted images for 1 year (they won't change)
            'Cache-Control': 'public, max-age=31536000, immutable',
        }
    )


def _run_ffmpeg(*args: str, suffix: str, timeout: int) -> bytes:
    """
    Run ffmpeg and return the file it writes.
    
    Raises:
        RuntimeError: If ffmpeg is missing, fails, takes too long or writes nothing
    """
    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / f"output{suffix}"
        try:
            with _ffmpeg_slots:
                result = subprocess.run(
                    ['ffmpeg', '-nostdin', '-y', *args, str(output)],
                    capture_output=True,
                    timeout=timeout,
                )
        except FileNotFoundError:
            raise RuntimeError("ffmpeg is not installed") from None
        except subprocess.TimeoutExpired:
            raise RuntimeError("ffmpeg timed out") from None
        
        if result.returncode != 0:
            raise RuntimeError(result.stderr.decode(errors='replace')[-500:])
        if not output.exists() or not output.stat().st_size:
            raise RuntimeError("ffmpeg produced no output")
        return output.read_bytes()


def _convert_audio_to_aac(file_path: Path) -> Response:
    """
    Convert CAF/AIFF audio to AAC (M4A) for browser compatibility.
    
    iMessage voice messages are stored as CAF (Core Audio Format) files,
    which most browsers don't support.
    """
    try:
        audio_data = _run_ffmpeg(
            '-i', str(file_path),
            '-c:a', 'aac', '-b:a', '128k',
            '-movflags', '+faststart',  # Start playing before all is loaded
            suffix='.m4a',
            timeout=30,
        )
    except RuntimeError as e:
        raise HTTPException(
            status_code=500,
            detail={
                "error": {
                    "code": "CONVERSION_FAILED",
                    "message": f"Failed to convert audio: {e}",
                    "details": {}
                }
            }
        ) from e
    
    return Response(
        content=audio_data,
        media_type='audio/mp4',
        headers={
            'Content-Disposition': content_disposition(f'{file_path.stem}.m4a', 'inline'),
            # Cache converted audio for 1 year (source files don't change)
            'Cache-Control': 'public, max-age=31536000, immutable',
        }
    )


# =============================================================================
# THUMBNAIL GENERATION
# =============================================================================

def _generate_thumbnail(source_path: Optional[str], mime_type: Optional[str]) -> bytes:
    """
    Generate a JPEG thumbnail for an image or video.
    
    Raises:
        HTTPException: 404 if there is no file, or no thumbnail can be made of it
    """
    source_file = Path(source_path) if source_path else None
    if not source_file or not source_file.is_file():
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "SOURCE_NOT_FOUND",
                    "message": "Source file not found on disk",
                    "details": {}
                }
            }
        )
    
    mime_type = mime_type or guess_mime_type(source_file)
    thumbnail_data = make_thumbnail(source_file, mime_type)
    if not thumbnail_data:
        raise HTTPException(
            status_code=404,
            detail={
                "error": {
                    "code": "THUMBNAIL_GENERATION_FAILED",
                    "message": f"Cannot generate thumbnail for type: {mime_type}",
                    "details": {}
                }
            }
        )
    return thumbnail_data


def make_thumbnail(path: Path, mime_type: str) -> Optional[bytes]:
    """Make a JPEG thumbnail of an image or video, or return None."""
    if mime_type.startswith('image/'):
        return _generate_image_thumbnail(path)
    if mime_type.startswith('video/'):
        return _generate_video_thumbnail(path)
    return None


def _generate_image_thumbnail(source_path: Path) -> Optional[bytes]:
    """Generate a JPEG thumbnail from an image, or return None if that fails."""
    try:
        with Image.open(source_path) as image:
            thumbnail = _to_rgb(image)
        thumbnail.thumbnail(THUMBNAIL_SIZE, Image.Resampling.LANCZOS)
        
        buffer = BytesIO()
        thumbnail.save(buffer, format='JPEG', quality=THUMBNAIL_QUALITY, optimize=True)
        return buffer.getvalue()
    except Exception as e:
        logger.warning(f"Failed to generate image thumbnail for {source_path.name}: {e}")
        return None


def _generate_video_thumbnail(source_path: Path) -> Optional[bytes]:
    """
    Generate a JPEG thumbnail from a video, or return None if that fails.
    
    Uses the frame at 1 second, or the first one for videos shorter than that.
    """
    width, height = THUMBNAIL_SIZE
    # The second video of these is the original without its overlay
    first = ['-map', '0:v:0'] if source_path.suffix.lower() == '.mkv' else []
    for seek in (['-ss', '1'], []):
        try:
            return _run_ffmpeg(
                *seek,
                '-i', str(source_path),
                *first,
                '-frames:v', '1',
                '-vf', f'scale={width}:{height}:force_original_aspect_ratio=decrease',
                '-q:v', '2',
                suffix='.jpg',
                timeout=10,
            )
        except RuntimeError as e:
            error = e
    logger.warning(f"Failed to generate video thumbnail for {source_path.name}: {error}")
    return None
