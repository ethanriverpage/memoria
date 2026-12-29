import { useState, useEffect, useLayoutEffect, useCallback, useRef } from 'react';
import ConversationList from './ConversationList';
import ConversationHeader from './layout/ConversationHeader';
import ContactInfoModal from './common/ContactInfoModal';
import GroupChatInfoModal from './common/GroupChatInfoModal';
import MessageList from './messages/MessageList';
import { getConversation, fetchMoreMessages, searchConversation } from '../services/api';
import { getConversationName } from '../utils/conversation';
import { Button, Spinner } from './ui/Button';
import { BackButton, ListDetail } from './ui/ListDetail';
import { EmptyState, ErrorState, MessagesSkeleton } from './ui/StateView';
import styles from '../styles/ViewerInterface.module.css';

// Number of messages to fetch per page
const MESSAGES_PER_PAGE = 50;
// Distance in pixels from either end at which more messages are loaded
const SCROLL_THRESHOLD = 200;

const NO_SEARCH = {
  query: '', matches: [], current: -1, hasMore: false, searching: false, error: null,
};

/**
 * ViewerInterface - Multi-platform conversation browser.
 * Two-pane layout with conversation list on the left and messages on the right.
 * Supports platform tabs for contacts with conversations on multiple platforms.
 * 
 * @param {string} conversationId - Conversation to show, from the URL
 * @param {string} messageId - Message to scroll to, from the URL
 * @param {Object} urlFilters - Filters and sort order from the URL
 * @param {function} onConversationChange - Callback when conversation selection changes
 * @param {function} onOpenMessage - Called with the conversation and message ID of a result
 * @param {function} onFiltersChange - Callback when filter/sort state changes
 * @param {number} dataVersion - Changes when messages or contacts did
 * @param {function} onDataChange - Callback when a contact was changed here
 * @param {function} onOpenExports - Goes to the exports
 */
function ViewerInterface({
  conversationId,
  messageId,
  urlFilters,
  onConversationChange,
  onOpenMessage,
  onFiltersChange,
  dataVersion,
  onDataChange,
  onOpenExports,
}) {
  const [conversationData, setConversationData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);
  // 'older' or 'newer' while more messages are loading
  const [loadingMore, setLoadingMore] = useState(null);
  // The direction in which more messages failed to load
  const [failedMore, setFailedMore] = useState(null);
  const [infoOpen, setInfoOpen] = useState(false);
  // Search in the conversation: message IDs of the matches, oldest first
  const [search, setSearch] = useState(NO_SEARCH);
  // Message that was linked to or found
  const [highlightMessageId, setHighlightMessageId] = useState(null);
  
  const messageContainerRef = useRef(null);
  // The latest request. Answers to earlier ones are ignored.
  const requestRef = useRef(null);
  const loadingMoreRef = useRef(false);
  // What to keep in view while media loads: 'newest', a message ID or null
  const anchorRef = useRef(null);
  const lastScrollTopRef = useRef(0);
  // Distance from the bottom to restore after older messages are prepended
  const restoreFromBottomRef = useRef(null);

  // Show a conversation from its end, or around one message
  const openConversation = useCallback(async (id, targetId) => {
    const request = {};
    requestRef.current = request;
    loadingMoreRef.current = false;
    setLoadingMore(null);
    setFailedMore(null);
    setError(null);
    try {
      const data = await getConversation(id, { limit: MESSAGES_PER_PAGE, around: targetId });
      if (requestRef.current !== request) return;
      
      const found = data.messages.some((message) => message.id === targetId);
      anchorRef.current = found ? targetId : 'newest';
      lastScrollTopRef.current = 0;
      restoreFromBottomRef.current = null;
      setHighlightMessageId(found ? targetId : null);
      setConversationData(data);
    } catch (err) {
      if (requestRef.current !== request) return;
      setError(err.message);
      setConversationData(null);
    }
    setLoading(false);
  }, []);

  useEffect(() => {
    setSearch(NO_SEARCH);
    if (conversationId) {
      setLoading(true);
      openConversation(conversationId, messageId);
    } else {
      setLoading(false);
      setError(null);
      setConversationData(null);
    }
    return () => {
      requestRef.current = null;
    };
  }, [conversationId, messageId, dataVersion, openConversation]);

  const loadMoreMessages = useCallback(async (direction) => {
    const cursorKey = direction === 'older' ? 'olderCursor' : 'newerCursor';
    if (!conversationData?.[cursorKey] || loadingMoreRef.current || !requestRef.current) {
      return;
    }
    
    const request = requestRef.current;
    loadingMoreRef.current = true;
    setLoadingMore(direction);
    setFailedMore(null);
    try {
      const { messages, cursor } = await fetchMoreMessages(
        conversationData, direction, MESSAGES_PER_PAGE
      );
      if (requestRef.current !== request) return;
      
      if (direction === 'older') {
        const container = messageContainerRef.current;
        if (container) {
          restoreFromBottomRef.current = container.scrollHeight - container.scrollTop;
        }
      }
      setConversationData((prev) => ({
        ...prev,
        messages: direction === 'older'
          ? [...messages, ...prev.messages]
          : [...prev.messages, ...messages],
        [cursorKey]: cursor,
      }));
    } catch (err) {
      console.error('Error loading more messages:', err);
      if (requestRef.current === request) setFailedMore(direction);
    } finally {
      if (requestRef.current === request) {
        loadingMoreRef.current = false;
        setLoadingMore(null);
      }
    }
  }, [conversationData]);

  // Keep the newest message or the linked one in view, unless the user has scrolled away
  const scrollToAnchor = useCallback(() => {
    const container = messageContainerRef.current;
    const anchor = anchorRef.current;
    if (!container || !anchor) return;
    
    if (anchor === 'newest') {
      container.scrollTop = container.scrollHeight;
    } else {
      // Message IDs can have special characters such as colons
      const element = container.querySelector(`#message-${CSS.escape(anchor)}`);
      if (!element) return;
      const offset = element.getBoundingClientRect().top - container.getBoundingClientRect().top;
      container.scrollTop += offset - (container.clientHeight - element.offsetHeight) / 2;
    }
    lastScrollTopRef.current = container.scrollTop;
  }, []);

  const releaseAnchor = useCallback(() => {
    anchorRef.current = null;
  }, []);

  // Position the view once messages are in the DOM, before the browser paints
  useLayoutEffect(() => {
    const container = messageContainerRef.current;
    if (loading || !container) return;

    if (restoreFromBottomRef.current !== null) {
      container.scrollTop = container.scrollHeight - restoreFromBottomRef.current;
      lastScrollTopRef.current = container.scrollTop;
      restoreFromBottomRef.current = null;
    }
    scrollToAnchor();
  }, [conversationData, loading, scrollToAnchor]);

  const handleScroll = useCallback((e) => {
    const container = e.target;
    
    // Media loading only makes the list taller, so moving up means the user scrolled
    if (anchorRef.current === 'newest' && container.scrollTop < lastScrollTopRef.current) {
      releaseAnchor();
    }
    lastScrollTopRef.current = container.scrollTop;
    
    // Wait for "Try again" after an error, rather than failing on every scroll
    if (failedMore) return;
    const { scrollTop, scrollHeight, clientHeight } = container;
    if (scrollTop < SCROLL_THRESHOLD && conversationData?.olderCursor) {
      loadMoreMessages('older');
    } else if (scrollHeight - scrollTop - clientHeight < SCROLL_THRESHOLD) {
      loadMoreMessages('newer');
    }
  }, [conversationData, failedMore, loadMoreMessages, releaseAnchor]);

  const handleSelectConversation = useCallback((conversation) => {
    onConversationChange(conversation.id);
  }, [onConversationChange]);

  const handleRetry = () => {
    setLoading(true);
    openConversation(conversationId, messageId);
  };

  // Handle copying a link to a specific message
  const handleCopyMessageLink = useCallback(async (id) => {
    const params = new URLSearchParams({ conversation: conversationId, message: id });
    const url = `${window.location.origin}${window.location.pathname}#viewer?${params}`;
    await navigator.clipboard.writeText(url);
  }, [conversationId]);

  // Go to a match, loading the messages around it if needed
  const showMatch = useCallback((ids, index) => {
    const id = ids[index];
    setSearch((prev) => ({ ...prev, current: index }));
    if (conversationData.messages.some((message) => message.id === id)) {
      anchorRef.current = id;
      setHighlightMessageId(id);
      scrollToAnchor();
    } else {
      openConversation(conversationData.id, id);
    }
  }, [conversationData, openConversation, scrollToAnchor]);

  const handleSearchChange = useCallback((query) => {
    setHighlightMessageId(null);
    setSearch({ ...NO_SEARCH, query, searching: Boolean(query.trim()) });
  }, []);

  const handleSearchNavigate = useCallback((step) => {
    const count = search.matches.length;
    if (count) showMatch(search.matches, (search.current + step + count) % count);
  }, [search, showMatch]);

  // Search all messages on the server once typing pauses, then show the newest match
  const showMatchRef = useRef(showMatch);
  const conversationRef = useRef(conversationData);
  useEffect(() => {
    showMatchRef.current = showMatch;
    conversationRef.current = conversationData;
  }, [showMatch, conversationData]);
  useEffect(() => {
    if (!search.query.trim()) return;
    let current = true;
    const timer = setTimeout(async () => {
      let result = { ids: [], hasMore: false };
      let failure = null;
      try {
        result = await searchConversation(conversationRef.current, search.query);
      } catch (err) {
        console.error('Search failed:', err);
        failure = err.message;
      }
      if (!current) return;
      setSearch((prev) => ({
        ...prev,
        matches: result.ids,
        hasMore: result.hasMore,
        searching: false,
        error: failure,
      }));
      if (result.ids.length) showMatchRef.current(result.ids, result.ids.length - 1);
    }, 250);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [search.query]);

  // Check if this is a group chat
  const isGroupChat = conversationData?.type === 'group';

  // Highlight search matches in message text
  const searchQuery = search.query;
  const currentMatchId = search.matches[search.current];
  const highlightText = useCallback((text, id) => {
    if (!searchQuery || !text) return text;
    
    const lowerText = text.toLowerCase();
    const lowerQuery = searchQuery.toLowerCase();
    
    if (!lowerText.includes(lowerQuery)) return text;
    
    // Check if this message contains the current match
    const isCurrentMatch = currentMatchId === id;
    
    const parts = [];
    let lastIndex = 0;
    let searchIndex = lowerText.indexOf(lowerQuery);
    
    while (searchIndex !== -1) {
      if (searchIndex > lastIndex) {
        parts.push(text.slice(lastIndex, searchIndex));
      }
      parts.push(
        <mark key={searchIndex} className={isCurrentMatch ? styles.currentMatch : styles.match}>
          {text.slice(searchIndex, searchIndex + searchQuery.length)}
        </mark>
      );
      lastIndex = searchIndex + searchQuery.length;
      searchIndex = lowerText.indexOf(lowerQuery, lastIndex);
    }
    
    if (lastIndex < text.length) {
      parts.push(text.slice(lastIndex));
    }
    
    return parts;
  }, [searchQuery, currentMatchId]);

  // All conversations with this contact (for platform tabs)
  const contactConversations = conversationData?.platform_conversations?.length
    ? conversationData.platform_conversations
    : [conversationData].filter(Boolean);

  const renderMore = (direction) => {
    if (loadingMore === direction) {
      return <div className={styles.more} role="status"><Spinner /> Loading {direction} messages</div>;
    }
    if (failedMore === direction) {
      return (
        <div className={styles.more} role="alert">
          Couldn&apos;t load {direction} messages.
          <Button variant="plain" onClick={() => loadMoreMessages(direction)}>Try again</Button>
        </div>
      );
    }
    return null;
  };

  const renderMessages = () => {
    if (loading) {
      return <div className={styles.scroller}><MessagesSkeleton /></div>;
    }
    return (
      <div
        className={styles.scroller}
        ref={messageContainerRef}
        // Reachable by keyboard, to scroll it
        tabIndex={0}
        role="region"
        aria-label="Messages"
        onScroll={handleScroll}
        onLoadCapture={scrollToAnchor}
        onLoadedMetadataCapture={scrollToAnchor}
        onWheel={releaseAnchor}
        onTouchMove={releaseAnchor}
        onPointerDown={releaseAnchor}
        onKeyDown={releaseAnchor}
      >
        {renderMore('older')}
        {conversationData.messages.length > 0 ? (
          <MessageList
            messages={conversationData.messages}
            platform={conversationData.platform}
            isGroupChat={isGroupChat}
            highlightMessageId={highlightMessageId}
            onCopyLink={handleCopyMessageLink}
            searchQuery={searchQuery}
            highlightText={highlightText}
          />
        ) : (
          <EmptyState title="No messages in this conversation" />
        )}
        {renderMore('newer')}
      </div>
    );
  };

  const renderDetail = () => {
    if (!conversationId) {
      return <EmptyState icon="message" title="Select a conversation" />;
    }
    if (conversationData) {
      return (
        <>
          <ConversationHeader
            key={conversationData.id}
            conversation={conversationData}
            conversations={contactConversations}
            onBack={() => onConversationChange(null)}
            onConversationChange={onConversationChange}
            onShowInfo={() => setInfoOpen(true)}
            search={search}
            onSearchChange={handleSearchChange}
            onSearchNavigate={handleSearchNavigate}
          />
          {renderMessages()}
        </>
      );
    }
    return (
      <>
        <div className={styles.placeholderHeader}>
          <BackButton label="Back to conversations" onClick={() => onConversationChange(null)} />
        </div>
        {error ? (
          <ErrorState title="Couldn't load this conversation" error={error} onRetry={handleRetry} />
        ) : (
          <div className={styles.scroller}><MessagesSkeleton /></div>
        )}
      </>
    );
  };

  return (
    <ListDetail
      showDetail={Boolean(conversationId)}
      sidebar={
        <ConversationList
          selectedConversationId={conversationId}
          selectedMessageId={messageId}
          onSelectConversation={handleSelectConversation}
          onOpenMessage={onOpenMessage}
          urlFilters={urlFilters}
          onFiltersChange={onFiltersChange}
          refreshKey={dataVersion}
          onOpenExports={onOpenExports}
        />
      }
    >
      {renderDetail()}
      {infoOpen && conversationData && (isGroupChat ? (
        <GroupChatInfoModal
          conversation={conversationData}
          onClose={() => setInfoOpen(false)}
        />
      ) : (
        <ContactInfoModal
          conversation={conversationData}
          name={getConversationName(conversationData)}
          onClose={() => setInfoOpen(false)}
          onContactUpdated={onDataChange}
        />
      ))}
    </ListDetail>
  );
}

export default ViewerInterface;
