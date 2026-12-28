"""Media-related utility functions."""

from typing import Optional


def get_attachment_type(mime_type: Optional[str], filename: Optional[str] = None) -> str:
    """Determine attachment type from mime type or filename extension.
    
    Args:
        mime_type: MIME type string (e.g., 'image/jpeg')
        filename: Original filename for extension-based fallback
        
    Returns:
        One of: 'image', 'video', 'audio', 'file'
    """
    if mime_type:
        if mime_type.startswith("image/"):
            return "image"
        if mime_type.startswith("video/"):
            return "video"
        if mime_type.startswith("audio/"):
            return "audio"
    
    # Fallback to extension-based detection when mime_type is missing
    if filename:
        ext = filename.lower().rsplit('.', 1)[-1] if '.' in filename else ''
        if ext in ('jpg', 'jpeg', 'png', 'gif', 'heic', 'heif', 'webp', 'tiff', 'bmp'):
            return "image"
        if ext in ('mp4', 'mov', 'avi', 'mkv', 'webm', '3gp', 'm4v'):
            return "video"
        if ext in ('mp3', 'm4a', 'wav', 'aac', 'caf', 'aiff', 'aif', 'ogg', 'flac'):
            return "audio"
    
    return "file"

