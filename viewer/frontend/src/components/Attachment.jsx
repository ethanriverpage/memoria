import { useRef, useState } from 'react';
import { API_HOST } from '../services/api';
import { getMediaUrl } from '../utils/media';
import { formatFileSize, formatPlaybackTime } from '../utils/format';
import { IconButton } from './ui/Button';
import Dialog from './ui/Dialog';
import FileIcon from './ui/FileIcon';
import Icon from './ui/Icon';
import styles from '../styles/Attachment.module.css';

/**
 * Image attachment that opens in full size.
 */
function ImageAttachment({ attachment }) {
  const [expanded, setExpanded] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState(false);

  if (error) return <MissingAttachment attachment={attachment} />;

  const url = getMediaUrl(attachment);
  const name = attachment.display_name || 'Image';

  return (
    <>
      <button
        type="button"
        className={styles.image}
        onClick={() => setExpanded(true)}
        aria-label={`Open ${name}`}
      >
        <img
          src={url}
          alt=""
          className={loaded ? styles.loaded : ''}
          onLoad={() => setLoaded(true)}
          onError={() => setError(true)}
        />
      </button>

      {expanded && (
        <Dialog full title={name} onClose={() => setExpanded(false)}>
          <div className={styles.lightboxBar}>
            <span className={styles.lightboxName}>{name}</span>
            <IconButton
              icon="close"
              label="Close"
              onStage
              onClick={() => setExpanded(false)}
            />
          </div>
          <div className={styles.lightbox}>
            <img src={url} alt={name} />
          </div>
        </Dialog>
      )}
    </>
  );
}

function VideoAttachment({ attachment }) {
  const [error, setError] = useState(false);
  if (error) return <MissingAttachment attachment={attachment} />;
  return (
    <video
      controls
      src={`${API_HOST}${attachment.media_url}`}
      className={styles.video}
      preload="metadata"
      aria-label={attachment.display_name || 'Video'}
      onError={() => setError(true)}
    />
  );
}

/**
 * Audio attachment with a small player.
 */
function AudioAttachment({ attachment, isFromMe }) {
  const audioRef = useRef(null);
  const [error, setError] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [duration, setDuration] = useState(0);
  const [time, setTime] = useState(0);

  if (error) return <MissingAttachment attachment={attachment} />;

  // The play and pause events update the button
  const togglePlaying = () => {
    if (playing) {
      audioRef.current.pause();
    } else {
      audioRef.current.play().catch((err) => console.error('Failed to play audio:', err));
    }
  };

  const seek = (e) => {
    audioRef.current.currentTime = Number(e.target.value);
    setTime(audioRef.current.currentTime);
  };

  return (
    <div className={`${styles.audio} ${isFromMe ? styles.sent : ''}`}>
      <audio
        ref={audioRef}
        src={`${API_HOST}${attachment.media_url}`}
        preload="metadata"
        onDurationChange={(e) => {
          // Unknown (infinite) for some recordings until they have played
          if (Number.isFinite(e.target.duration)) setDuration(e.target.duration);
        }}
        onTimeUpdate={(e) => setTime(e.target.currentTime)}
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onEnded={() => setTime(0)}
        onError={() => setError(true)}
      />
      <button
        type="button"
        className={styles.play}
        onClick={togglePlaying}
        aria-label={playing ? 'Pause' : 'Play'}
      >
        <Icon name={playing ? 'pause' : 'play'} size={18} />
      </button>
      <input
        type="range"
        className={styles.scrubber}
        min={0}
        max={duration || 1}
        step={0.1}
        value={time}
        onChange={seek}
        disabled={!duration}
        aria-label="Position"
        aria-valuetext={formatPlaybackTime(time)}
      />
      <span className={styles.audioTime}>{formatPlaybackTime(time || duration)}</span>
    </div>
  );
}

function FileAttachment({ attachment }) {
  return (
    <a
      href={`${API_HOST}${attachment.media_url}`}
      download={attachment.display_name}
      className={styles.file}
      target="_blank"
      rel="noopener noreferrer"
    >
      <FileIcon type={attachment.attachment_type} />
      <span className={styles.fileInfo}>
        <span className={styles.fileName}>{attachment.display_name || 'File'}</span>
        <span className={styles.fileDetail}>{formatFileSize(attachment.size_bytes)}</span>
      </span>
      <Icon name="download" size={16} />
    </a>
  );
}

/**
 * Placeholder for attachments that the export doesn't have.
 */
function MissingAttachment({ attachment }) {
  return (
    <div className={`${styles.file} ${styles.missing}`}>
      <FileIcon type={attachment.attachment_type} />
      <span className={styles.fileInfo}>
        <span className={styles.fileName}>{attachment.display_name || 'Attachment'}</span>
        <span className={styles.fileDetail}>File not available</span>
      </span>
    </div>
  );
}

/**
 * Normalize attachment fields, which have two names in API responses.
 */
function normalizeAttachment(attachment) {
  const mediaUrl = attachment.media_url || attachment.url;
  return {
    ...attachment,
    media_url: mediaUrl,
    attachment_type: attachment.attachment_type || attachment.type,
    display_name: attachment.display_name || attachment.filename,
    available: Boolean(mediaUrl) && attachment.available !== false,
  };
}

const RENDERERS = { image: ImageAttachment, video: VideoAttachment, audio: AudioAttachment };

/**
 * An attachment of a message, shown according to its type.
 */
function Attachment({ attachment: rawAttachment, isFromMe }) {
  const attachment = normalizeAttachment(rawAttachment);
  const Renderer = attachment.available
    ? RENDERERS[attachment.attachment_type] || FileAttachment
    : MissingAttachment;
  return <Renderer attachment={attachment} isFromMe={isFromMe} />;
}

export default Attachment;
