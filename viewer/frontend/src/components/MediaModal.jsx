import { useCallback, useEffect, useRef, useState } from 'react';
import { getMediaDetail } from '../services/api';
import { formatFullTimestamp } from '../utils/dateFormat';
import { formatFileSize, formatPlaybackTime } from '../utils/format';
import { getMediaUrl } from '../utils/media';
import { getPlatformName } from '../utils/platformTheme';
import { PlatformIcon } from './common/PlatformIcon';
import MessageList from './messages/MessageList';
import Avatar from './ui/Avatar';
import { Button, IconButton, Spinner } from './ui/Button';
import Dialog from './ui/Dialog';
import FileIcon from './ui/FileIcon';
import { Group, Row } from './ui/Group';
import styles from '../styles/MediaModal.module.css';

/** The photo or video itself. */
function MediaView({ item }) {
  const [failed, setFailed] = useState(false);
  const props = {
    src: getMediaUrl(item),
    className: styles.item,
    onError: () => setFailed(true),
  };
  if (failed) {
    return (
      <div className={styles.unavailable} role="alert">
        <FileIcon type={item.is_video ? 'video' : 'image'} size={40} />
        <p>This file can&apos;t be shown. Try downloading it.</p>
      </div>
    );
  }
  return item.is_video
    ? <video {...props} controls autoPlay playsInline />
    : <img {...props} alt={item.filename || 'Photo'} />;
}

/** The messages around an item, with its own in the middle. */
function MessageContext({ itemId }) {
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState(null);
  const scrollerRef = useRef(null);
  const targetRef = useRef(null);

  useEffect(() => {
    let current = true;
    setDetail(null);
    setError(null);
    getMediaDetail(itemId)
      .then((data) => current && setDetail(data))
      .catch((err) => current && setError(err.message));
    return () => {
      current = false;
    };
  }, [itemId]);

  // Again when images get their size
  const centerTarget = useCallback(() => {
    const scroller = scrollerRef.current;
    const target = targetRef.current;
    if (!target) return;
    scroller.scrollTop = target.offsetTop - (scroller.clientHeight - target.offsetHeight) / 2;
  }, []);
  useEffect(centerTarget, [detail, centerTarget]);

  let content;
  if (error) {
    content = <p className={styles.note}>Couldn&apos;t load the messages. {error}</p>;
  } else if (!detail) {
    content = <p className={styles.note} role="status"><Spinner /> Loading messages</p>;
  } else {
    content = (
      <MessageList
        messages={detail.message_context || []}
        platform={detail.platform}
        isGroupChat={detail.is_group}
        targetMessageRef={targetRef}
      />
    );
  }
  return (
    <div
      ref={scrollerRef}
      className={styles.context}
      onLoadCapture={centerTarget}
      tabIndex={0}
      role="region"
      aria-label="Messages around this item"
    >
      {content}
    </div>
  );
}

/** Who sent an item, and where. The platform and albums if it isn't from a message. */
function getOrigin(item) {
  if (!item.message_id) {
    return { name: getPlatformName(item.platform), detail: item.albums.join(', ') };
  }
  const chat = item.is_group
    ? item.conversation_name || 'Group chat'
    : item.contact?.display_name || 'Unknown';
  if (item.is_from_me) return { name: 'You', detail: `to ${chat}`, isMe: true };
  if (item.is_group && item.sender) {
    return { name: item.sender.display_name, photoUrl: item.sender.photo_url, detail: `in ${chat}` };
  }
  return { name: chat, photoUrl: item.contact?.photo_url };
}

/**
 * A photo or video in full size, next to its messages, if it has any, and details.
 *
 * @param {React.ReactNode} info - What to show next to it, instead of its messages
 * @param {function} onPrevious - Shows the previous item. Null if there is none.
 * @param {function} onNext - Shows the next item. Null if there is none.
 */
function MediaModal({ item, info, onClose, onPrevious, onNext }) {
  const handleKeyDown = (e) => {
    // The arrow keys seek in videos, and scroll the messages
    if (e.target.closest('video, [role="region"]')) return;
    if (e.key === 'ArrowLeft') onPrevious?.();
    if (e.key === 'ArrowRight') onNext?.();
  };

  // Leaving the tab closes this
  const showConversation = () => {
    window.location.hash = `viewer?${new URLSearchParams({
      conversation: item.conversation_id,
      message: item.message_id,
    })}`;
  };

  const origin = info ? null : getOrigin(item);
  const kind = item.is_video ? 'Video' : 'Photo';
  const details = [
    ['Name', item.filename],
    ['Size', formatFileSize(item.size_bytes)],
    ['Dimensions', item.width && item.height && `${item.width} × ${item.height}`],
    ['Duration', item.duration_ms && formatPlaybackTime(item.duration_ms / 1000)],
  ].filter(([, value]) => value);

  return (
    <Dialog
      full
      keepOnNavigate
      title={origin ? `${kind} from ${origin.name}` : `${kind} ${item.filename || ''}`}
      onClose={onClose}
      onKeyDown={handleKeyDown}
    >
      <div className={styles.layout}>
        <div className={styles.stage}>
          <div className={styles.bar}>
            <IconButton onStage icon="close" label="Close" onClick={onClose} />
            <IconButton
              onStage
              icon="download"
              label="Download"
              href={getMediaUrl(item)}
              download={item.filename || kind}
            />
          </div>
          <div className={styles.view}>
            <MediaView key={item.id} item={item} />
          </div>
          {/* Kept in place at either end, so that the focus stays */}
          <IconButton
            onStage
            className={styles.previous}
            icon="chevronLeft"
            label="Previous"
            aria-disabled={!onPrevious}
            onClick={() => onPrevious?.()}
          />
          <IconButton
            onStage
            className={styles.next}
            icon="chevronRight"
            label="Next"
            aria-disabled={!onNext}
            onClick={() => onNext?.()}
          />
        </div>

        <aside className={styles.info} aria-label="Details">
          {info || (
            <>
              <div className={styles.origin}>
                {item.message_id ? (
                  <Avatar name={origin.name} photoUrl={origin.photoUrl} isMe={origin.isMe} size={38} />
                ) : <PlatformIcon platform={item.platform} size="xl" decorative />}
                <div className={styles.originText}>
                  <h2 className={styles.name}>{origin.name}</h2>
                  {origin.detail && <p className={styles.secondary}>{origin.detail}</p>}
                  <p className={styles.secondary}>{formatFullTimestamp(item.timestamp)}</p>
                </div>
              </div>
              {item.caption && <p className={styles.caption} dir="auto">{item.caption}</p>}
              {item.message_id && (
                <>
                  <MessageContext itemId={item.id} />
                  <Button icon="message" onClick={showConversation}>Show in conversation</Button>
                </>
              )}
              <Group>
                {item.message_id && (
                  <Row
                    label="Platform"
                    value={
                      <>
                        <PlatformIcon platform={item.platform} size="xs" decorative />
                        {getPlatformName(item.platform)}
                      </>
                    }
                  />
                )}
                {details.map(([label, value]) => <Row key={label} label={label} value={value} />)}
              </Group>
            </>
          )}
        </aside>
      </div>
    </Dialog>
  );
}

export default MediaModal;
