import { useCallback } from 'react';
import { listConversations } from '../services/api';
import { usePagedList } from '../hooks/usePagedList';
import { useUrlFilters } from '../hooks/useUrlFilters';
import { formatRelativeTime } from '../utils/dateFormat';
import { plural } from '../utils/format';
import { PLATFORM_OPTIONS } from '../utils/platformTheme';
import { getConversationName } from '../utils/conversation';
import Avatar from './ui/Avatar';
import { SearchField } from './ui/Field';
import { ListHeader, ListRow, PagedRows } from './ui/ListDetail';
import { FilterMenu, SortMenu } from './ui/Menu';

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

/** The last message, or how many there are if it has no text. */
function getSubtitle({ last_message: message, message_count: count }) {
  if (!message?.preview) return plural(count, 'message');
  return message.is_from_me ? `You: ${message.preview}` : message.preview;
}

/**
 * Searchable list of all conversations.
 *
 * @param {string} selectedConversationId - Currently selected conversation ID
 * @param {function} onSelectConversation - Callback when conversation is selected
 * @param {Object} urlFilters - Filters and sort order from the URL
 * @param {function} onFiltersChange - Callback when filters or sort order change
 * @param {number} refreshKey - Change this value to trigger a data refresh
 * @param {function} onOpenImport - Goes to the import settings
 */
function ConversationList({
  selectedConversationId, onSelectConversation, urlFilters, onFiltersChange, refreshKey, onOpenImport,
}) {
  const { filters, setFilters, search, setSearch } = useUrlFilters(urlFilters, onFiltersChange);
  const { sort, platforms, types, search: query } = filters;

  const fetchPage = useCallback(({ limit, offset }) => listConversations(
    query,
    limit,
    sort,
    platforms.join(','),
    types.length === 1 ? types[0] : null, // Both means all
    offset
  ), [query, sort, platforms, types]);
  const list = usePagedList(fetchPage, refreshKey);

  const isFiltered = query || platforms.length > 0 || types.length === 1;
  const empty = isFiltered
    ? { title: 'No matches', children: 'Try another name, or clear the filters.' }
    : {
      icon: 'message',
      title: 'No messages yet',
      children: 'Import an export from iMessage, Instagram, Google Chat or Snapchat to read it here.',
      action: { label: 'Import messages', onClick: onOpenImport },
    };

  const renderRow = (conversation) => {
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
                {
                  title: 'Type',
                  options: TYPE_OPTIONS,
                  selected: types,
                  onChange: (value) => setFilters({ types: value }),
                },
              ]}
            />
            <SortMenu
              options={SORT_OPTIONS}
              value={sort}
              onChange={(value) => setFilters({ sort: value })}
            />
          </>
        }
      >
        <SearchField value={search} onChange={setSearch} label="Search conversations" />
      </ListHeader>
      <PagedRows list={list} noun="conversations" empty={empty} renderRow={renderRow} />
    </>
  );
}

export default ConversationList;
