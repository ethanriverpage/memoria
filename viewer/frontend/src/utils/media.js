import { API_HOST } from '../services/api';

/** The URL of a photo or video in full size. */
export function getMediaUrl({ media_url: url, mime_type: mimeType }) {
  // HEIC images are converted to JPEG on the server. The parameter skips failed
  // requests that browsers have cached from before that.
  const isHeic = /hei[cf]/.test(mimeType || '');
  const mark = url.includes('?') ? '&' : '?';
  return `${API_HOST}${url}${isHeic ? `${mark}converted=1` : ''}`;
}
