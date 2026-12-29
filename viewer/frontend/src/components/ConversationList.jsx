import { useCallback, useMemo, useState } from 'react';
import { listConversations, searchMessages } from '../services/api';
import { usePagedList } from '../hooks/usePagedList';
import { useUrlFilters } from '../hooks/useUrlFilters';
import { formatRelativeTime } from '../utils/dateFormat';
import { plural } from '../utils/format';
import { PLATFORM_OPTIONS } from '../utils/platformTheme';
import { getConversationName } from '../utils/conversation';
import { getDayBoundary, getSnippet, pageByCursor } from '../utils/search';
import ContactAutocomplete from './common/ContactAutocomplete';
import Avatar from './ui/Avatar';
import { SearchField, SegmentedControl, TextField } from './ui/Field';
import { ListHeader, ListRow, PagedRows } from './ui/ListDetail';
import { FilterMenu, SortMenu } from './ui/Menu';
import styles from '../styles/ConversationList.module.css';

const SORT_OPTIONS = [
  { value: 'recent', label: 'Newest first' },
  { value: 'oldest', label: 'Oldest first' },
  { value: 'alphabetical', label: 'Name' },
  { value: 'message_count', label: 'Most messages' },
];

const TYPE_OPTIONS = [
  { value: 'direct', label: 'Direct messages' },
  { value: 'group', label: 'Group chats' },
];

// What the text is searched for in
const SCOPE_OPTIONS = [
  { value: 'names', label: 'Names' },
  { value: 'messages', label: 'Messages' },
];

/** The last message, or how many there are if it has no text. */
function getSubtitle({ last_message: message, message_count: count }) {
  if (!message?.preview) return plural(count, 'message');
  return message.is_from_me ? `You: ${message.preview}` : message.preview;
}

/** Who wrote a found message, if the conversation's name doesn't tell, and its text. */
function MessageSnippet({ message }) {
  let sender = null;
  if (message.is_from_me) sender = 'You';
  else if (message.conversation.type === 'group') sender = message.contact_name;
  return (
    <>
      {sender && `${sender}: `}
      {getSnippet(message.highlight).map(({ text, match }, index) => (
        match ? <mark key={index} className={styles.match}>{text}</mark> : text
      ))}
    </>
  );
}

/** The contact and dates that found messages are from. */
function MessageFilters({ contact, after, before, onChange }) {
  const [contactText, setContactText] = useState('');
  return (
    <>
      <ContactAutocomplete
        label="Chats with"
        value={contactText}
        onChange={setContactText}
        selectedContact={contact}
        onSelectContact={(value) => {
          onChange({ contact: value });
          setContactText('');
        }}
      />
      <label className={styles.date}>
        From
        <TextField
          type="date"
          value={after}
          max={before || '9999-12-31'}
          onChange={(e) => onChange({ after: e.target.value })}
        />
      </label>
      <label className={styles.date}>
        To
        <TextField
          type="date"
          value={before}
          min={after || undefined}
          max="9999-12-31"
          onChange={(e) => onChange({ before: e.target.value })}
        />
      </label>
    </>
  );
}

/**
 * List of all conversations. Its search finds conversations by name, or messages in all
 * of them.
 *
 * @param {string} selectedConversationId - Currently selected conversation ID
 * @param {string} selectedMessageId - Message that was linked to or opened
 * @param {function} onSelectConversation - Callback when conversation is selected
 * @param {function} onOpenMessage - Called with the conversation and message ID of a result
 * @param {Object} urlFilters - Filters and sort order from the URL
 * @param {function} onFiltersChange - Callback when filters or sort order change
 * @param {number} refreshKey - Change this value to trigger a data refresh
 * @param {function} onOpenExports - Goes to the exports
 */
function ConversationList({
  selectedConversationId, selectedMessageId, onSelectConversation, onOpenMessage,
  urlFilters, onFiltersChange, refreshKey, onOpenExports,
}) {
  const { filters, setFilters, search, setSearch } = useUrlFilters(urlFilters, onFiltersChange);
  // The contact is not in the URL, which would only have its ID
  const {
    sort, platforms, types, search: query, scope, after, before, contact = null,
  } = filters;
  const inMessages = scope === 'messages' && Boolean(query.trim());

  const fetchMessages = useMemo(() => pageByCursor(({ limit, cursor }) => searchMessages(query, {
    platform: platforms.join(','),
    contactId: contact?.id,
    after: getDayBoundary(after),
    before: getDayBoundary(before, true),
    limit,
    cursor,
  })), [query, platforms, contact, after, before]);
  const fetchConversations = useCallback(({ limit, offset }) => listConversations(
    query,
    limit,
    sort,
    platforms.join(','),
    types.length === 1 ? types[0] : null, // Both means all
    offset
  ), [query, sort, platforms, types]);
  const list = usePagedList(inMessages ? fetchMessages : fetchConversations, refreshKey);

  const isFiltered = query || platforms.length > 0 || types.length === 1;
  let empty;
  if (inMessages) {
    empty = { title: 'No matches' };
  } else if (isFiltered) {
    empty = {
      title: 'No matches',
      action: query.trim() && {
        label: 'Search messages', onClick: () => setFilters({ scope: 'messages' }),
      },
    };
  } else {
    empty = {
      icon: 'message',
      title: 'No messages yet',
      action: { label: 'Import messages', onClick: onOpenExports },
    };
  }

  const renderMessage = (message) => {
    const { conversation } = message;
    const name = getConversationName(conversation);
    const isGroup = conversation.type === 'group';
    return (
      <ListRow
        avatar={
          <Avatar
            name={name}
            isGroup={isGroup}
            photoUrl={isGroup ? conversation.group_photo_url : conversation.contact_photo_url}
          />
        }
        name={name}
        time={formatRelativeTime(message.timestamp)}
        subtitle={<MessageSnippet message={message} />}
        platforms={[message.platform]}
        selected={message.id === selectedMessageId}
        onClick={() => onOpenMessage(message.conversation_id, message.id)}
        wrap
      />
    );
  };

  const renderConversation = (conversation) => {
    const name = getConversationName(conversation);
    const isGroup = conversation.type === 'group';
    // A platform tab can show another conversation of the same contact
    const selected = conversation.id === selectedConversationId ||
      conversation.platform_conversations?.some((c) => c.id === selectedConversationId);
    return (
      <ListRow
        avatar={
          <Avatar
            name={name}
            isGroup={isGroup}
            photoUrl={isGroup ? conversation.group_photo_url : conversation.contact_photo_url}
          />
        }
        name={name}
        time={conversation.last_message?.timestamp &&
          formatRelativeTime(conversation.last_message.timestamp)}
        subtitle={getSubtitle(conversation)}
        platforms={conversation.platforms}
        selected={selected}
        onClick={() => onSelectConversation(conversation)}
      />
    );
  };

  // Right after switching, the list still has what it had before
  const renderRow = (item) => (item.message_id ? renderMessage(item) : renderConversation(item));

  return (
    <>
      <ListHeader
        title="Messages"
        count={list.total}
        actions={
          <>
            <FilterMenu
              sections={[
                {
                  title: 'Platform',
                  options: PLATFORM_OPTIONS,
                  selected: platforms,
                  onChange: (value) => setFilters({ platforms: value }),
                },
                !inMessages && {
                  title: 'Type',
                  options: TYPE_OPTIONS,
                  selected: types,
                  onChange: (value) => setFilters({ types: value }),
                },
              ].filter(Boolean)}
              fieldCount={inMessages ? [contact, after, before].filter(Boolean).length : 0}
              onClearFields={() => setFilters({ contact: null, after: '', before: '' })}
            >
              {inMessages && (
                <MessageFilters
                  contact={contact}
                  after={after}
                  before={before}
                  onChange={setFilters}
                />
              )}
            </FilterMenu>
            {!inMessages && (
              <SortMenu
                options={SORT_OPTIONS}
                value={sort}
                onChange={(value) => setFilters({ sort: value })}
              />
            )}
          </>
        }
      >
        <div className={styles.search}>
          <SearchField value={search} onChange={setSearch} label="Search" />
          {search.trim() && (
            <SegmentedControl
              options={SCOPE_OPTIONS}
              value={scope}
              onChange={(value) => setFilters({ scope: value })}
              label="Search in"
            />
          )}
        </div>
      </ListHeader>
      <PagedRows list={list} noun={inMessages ? 'messages' : 'conversations'} empty={empty} renderRow={renderRow} />
    </>
  );
}

export default ConversationList;
