import { useEffect, useState } from 'react';
import Attachment from './Attachment';
import { formatMessageTime, formatFullTimestamp } from '../utils/dateFormat';
import { getPlatformName } from '../utils/platformTheme';
import Icon from './ui/Icon';
import styles from '../styles/MessageBubble.module.css';

// What was shared, if Instagram no longer has it
const UNAVAILABLE_SHARES = {
  story: ['Story unavailable', 'This story is no longer available.'],
  attachment: ['Post unavailable', 'This post or reel is no longer available.'],
  unknown: ['Message unavailable', 'This message is no longer available.'],
};
const UNAVAILABLE_SHARE = [
  'Shared content unavailable', 'This post, story or reel is no longer available.',
];
const UNAVAILABLE_SNAP = ['Media unavailable', 'The Snapchat export does not include this.'];

/** In place of shares and snaps that the export doesn't have. */
function UnavailableContent({ isSnap, type }) {
  const [title, text] = isSnap
    ? UNAVAILABLE_SNAP
    : UNAVAILABLE_SHARES[type] || UNAVAILABLE_SHARE;
  return (
    <div className={styles.card}>
      <div className={styles.cardTitle}>
        <Icon name={isSnap ? 'image' : 'link'} size={16} />
        {title}
      </div>
      <div className={styles.cardText}>{text}</div>
    </div>
  );
}

const SHARED_ICONS = { story: 'image', reel: 'video', post: 'image' };

/**
 * Card showing shared content context (story/post/reel being shared or replied to).
 */
function SharedContentCard({ sharedContent, platform }) {
  const { type, url, caption, original_poster: poster, is_share_only: isShare } = sharedContent;
  const kind = SHARED_ICONS[type] ? type : 'post';
  return (
    <div className={styles.card}>
      <div className={styles.cardTitle}>
        <Icon name={SHARED_ICONS[kind]} size={16} />
        {isShare ? 'Shared' : 'Replied to'} {kind}{poster && ` by @${poster}`}
      </div>
      {caption && <div className={styles.cardCaption} dir="auto">{caption}</div>}
      <a href={url} target="_blank" rel="noopener noreferrer" className={styles.cardLink}>
        View on {getPlatformName(platform)}
      </a>
    </div>
  );
}

/** Emoji reactions, on the corner of a message. */
function Reactions({ reactions }) {
  return (
    <ul className={styles.reactions} aria-label="Reactions">
      {reactions.map(({ emoji, count, reactors }, index) => {
        const names = reactors?.map((reactor) => reactor.name).filter(Boolean).join(', ');
        return (
          <li key={index} className={styles.reaction} title={names || undefined}>
            {emoji}
            {count > 1 && <span className={styles.reactionCount}>{count}</span>}
          </li>
        );
      })}
    </ul>
  );
}

/** Copies a link to a message, and says so. */
function CopyLinkButton({ messageId, onCopyLink }) {
  // null, 'copied' or 'failed'
  const [result, setResult] = useState(null);
  useEffect(() => {
    if (!result) return;
    const timer = setTimeout(() => setResult(null), 2000);
    return () => clearTimeout(timer);
  }, [result]);

  const handleClick = async () => {
    try {
      await onCopyLink(messageId);
      setResult('copied');
    } catch (err) {
      console.error('Failed to copy link:', err);
      setResult('failed');
    }
  };

  const label = { copied: 'Link copied', failed: "Couldn't copy the link" }[result]
    || 'Copy link to message';
  return (
    <button
      type="button"
      className={`${styles.copyLink} ${result ? styles.showResult : ''}`}
      onClick={handleClick}
      title={label}
      aria-label={label}
    >
      <Icon name={{ copied: 'check', failed: 'alert' }[result] || 'link'} size={16} />
      <span className={styles.copyStatus} role="status">{result && label}</span>
    </button>
  );
}

/**
 * One message: attachments, shared content, and text, with its time below.
 */
function MessageBubble({
  message,
  platform = null,
  showSender = false,
  isHighlighted = false,
  isConsecutive = false,
  hideTimestamp = false,
  onCopyLink = null,
}) {
  const {
    sender, text, timestamp, is_from_me: isFromMe, message_type: type, raw_metadata: metadata,
  } = message;
  const reactions = message.reactions || [];
  const attachments = (message.attachments || []).filter(
    (attachment) => !attachment.filename?.endsWith('.pluginPayloadAttachment')
  );
  // U+FFFC marks where iMessage puts an attachment in the text
  const hasText = Boolean(text?.replace(/\ufffc/g, '').trim());
  const sharedContent = metadata?.shared_content;
  const hasSharedContent = Boolean(sharedContent?.url);
  const isSnapUnavailable = metadata?.media_unavailable === true;
  const isEmpty = !hasText && !attachments.length && !hasSharedContent;

  const isUnavailable = isSnapUnavailable
    || type === 'unavailable_content'
    || metadata?.deleted_share === true
    || (sharedContent && !hasSharedContent)
    || (isEmpty && reactions.length > 0);

  const classes = [
    styles.message,
    isFromMe ? styles.sent : styles.received,
    isConsecutive && styles.consecutive,
    isHighlighted && styles.highlighted,
    reactions.length > 0 && styles.hasReactions,
  ].filter(Boolean).join(' ');

  return (
    <div className={classes}>
      {showSender && !isFromMe && (
        <div className={styles.sender} dir="auto">{sender || message.sender_name || 'Unknown'}</div>
      )}

      <div className={styles.content}>
        {attachments.map((attachment, index) => (
          <Attachment
            key={attachment.id || index}
            attachment={attachment}
            isFromMe={isFromMe}
          />
        ))}
        {isUnavailable && (
          <UnavailableContent isSnap={isSnapUnavailable} type={metadata?.unavailable_type} />
        )}
        {hasSharedContent && <SharedContentCard sharedContent={sharedContent} platform={platform} />}
        {hasText && !isUnavailable && (
          <div className={styles.bubble} dir="auto">{message.highlightedText || text}</div>
        )}
        {isEmpty && !isUnavailable && (
          <div className={`${styles.bubble} ${styles.empty}`}>Empty message</div>
        )}
        {reactions.length > 0 && <Reactions reactions={reactions} />}
        {onCopyLink && message.id && (
          <CopyLinkButton messageId={message.id} onCopyLink={onCopyLink} />
        )}
      </div>

      {!hideTimestamp && (
        <time className={styles.time} dateTime={timestamp} title={formatFullTimestamp(timestamp)}>
          {formatMessageTime(timestamp)}
        </time>
      )}
    </div>
  );
}

export default MessageBubble;
