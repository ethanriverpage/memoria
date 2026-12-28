import { Fragment, useMemo } from 'react';
import MessageBubble from '../MessageBubble';
import { DateSeparator } from './DateSeparator';
import { SystemMessage } from './SystemMessage';
import { shouldShowDateSeparator, isSameMinute } from '../../utils/dateFormat';

/**
 * Check if a message is a system message.
 */
function isSystemMessage(message) {
  return message.type === 'system' || message.system_action;
}

/**
 * Check if two messages are from the same person. Several people can share a name.
 */
function isSameSender(a, b) {
  return a.is_from_me === b.is_from_me &&
    (a.sender_id || a.sender) === (b.sender_id || b.sender);
}

/**
 * Preprocess messages to include metadata needed for rendering.
 * This combines messages with their date separators and computes display properties.
 */
function preprocessMessages(messages, isGroupChat) {
  return messages.map((message, index) => {
    const prevMessage = index > 0 ? messages[index - 1] : null;
    const nextMessage = index < messages.length - 1 ? messages[index + 1] : null;
    const showDateSeparator = shouldShowDateSeparator(
      prevMessage?.timestamp,
      message.timestamp
    );

    const isSystem = isSystemMessage(message);

    // Determine if sender name should be shown (for group chats)
    const shouldShowSenderName = !isSystem && isGroupChat && !message.is_from_me && (
      !prevMessage ||
      !isSameSender(prevMessage, message) ||
      showDateSeparator ||
      isSystemMessage(prevMessage)
    );

    // Check if this is a consecutive message from the same sender
    const isConsecutive = prevMessage && 
      !showDateSeparator && 
      !isSystemMessage(prevMessage) &&
      !isSystem &&
      isSameSender(prevMessage, message);

    // Hide timestamp if the NEXT message is from the same sender within the same minute
    // This shows the timestamp on the last message in a group (bottom)
    const nextIsConsecutiveSameMinute = nextMessage &&
      !isSystemMessage(nextMessage) &&
      !isSystem &&
      !shouldShowDateSeparator(message.timestamp, nextMessage.timestamp) &&
      isSameSender(nextMessage, message) &&
      isSameMinute(message.timestamp, nextMessage.timestamp);

    return {
      message,
      index,
      showDateSeparator,
      isSystem,
      shouldShowSenderName,
      isConsecutive,
      hideTimestamp: nextIsConsecutiveSameMinute,
    };
  });
}

/**
 * The messages of a conversation, oldest first, with date separators.
 * Used for conversations, and compactly for the context of media and for previews.
 *
 * @param {string} platform - Used for messages that don't have their own
 * @param {string} highlightMessageId - Message that was linked to or found
 * @param {React.Ref} targetMessageRef - Set to the element of the highlighted message
 * @param {function} onCopyLink - Copies a link to a message ID. Leave out for no button.
 * @param {function} highlightText - Marks matches of searchQuery in a text
 */
function MessageList({
  messages,
  platform,
  isGroupChat = false,
  highlightMessageId = null,
  targetMessageRef = null,
  onCopyLink = null,
  searchQuery = '',
  highlightText = null,
}) {
  const items = useMemo(
    () => preprocessMessages(messages, isGroupChat), [messages, isGroupChat]);

  return items.map((item) => {
    const { message, index } = item;
    const isHighlighted = highlightMessageId === message.id || message.is_target;
    return (
      <Fragment key={message.id || index}>
        {item.showDateSeparator && <DateSeparator timestamp={message.timestamp} />}
        {item.isSystem ? (
          <SystemMessage message={message} />
        ) : (
          <div
            ref={isHighlighted ? targetMessageRef : null}
            id={message.id ? `message-${message.id}` : undefined}
          >
            <MessageBubble
              message={searchQuery && highlightText
                ? { ...message, highlightedText: highlightText(message.text, message.id) }
                : message}
              platform={platform || message.platform}
              showSender={item.shouldShowSenderName}
              isHighlighted={isHighlighted}
              isConsecutive={item.isConsecutive}
              hideTimestamp={item.hideTimestamp}
              onCopyLink={onCopyLink}
            />
          </div>
        )}
      </Fragment>
    );
  });
}

export default MessageList;
