import { useRef, useEffect, useState } from 'react';
import { PlatformIcon, PlatformTab } from '../common/PlatformIcon';
import { getConversationName } from '../../utils/conversation';
import { plural } from '../../utils/format';
import { getPlatformName } from '../../utils/platformTheme';
import Avatar from '../ui/Avatar';
import { IconButton } from '../ui/Button';
import { SearchField } from '../ui/Field';
import { BackButton } from '../ui/ListDetail';
import styles from '../../styles/ConversationHeader.module.css';

/** What the search in the conversation found, in words. */
function getSearchStatus({ query, matches, current, hasMore, searching, error }) {
  if (!query.trim() || searching) return '';
  if (error) return 'Search failed';
  if (!matches.length) return 'No matches';
  return `${current + 1} of ${matches.length}${hasMore ? '+' : ''}`;
}

function SearchBar({ search, onChange, onNavigate, onClose }) {
  const inputRef = useRef(null);
  useEffect(() => inputRef.current.focus(), []);

  const handleKeyDown = (e) => {
    if (e.key === 'Escape') {
      onClose();
    } else if (e.key === 'Enter') {
      e.preventDefault();
      // The newest match is shown first, so go on to older ones
      onNavigate(e.shiftKey ? 1 : -1);
    }
  };

  const single = search.matches.length <= 1;
  return (
    <div className={styles.search} role="search">
      <SearchField
        ref={inputRef}
        className={styles.searchField}
        value={search.query}
        onChange={onChange}
        onKeyDown={handleKeyDown}
        label="Search in conversation"
      />
      <span className={styles.searchStatus} role="status">{getSearchStatus(search)}</span>
      <IconButton icon="chevronUp" label="Older match" disabled={single} onClick={() => onNavigate(-1)} />
      <IconButton icon="chevronDown" label="Newer match" disabled={single} onClick={() => onNavigate(1)} />
      <IconButton icon="close" label="Close search" onClick={onClose} />
    </div>
  );
}

/**
 * Who a conversation is with, and search in it. Has a tab for each of the contact's
 * conversations, unless they are shown as one.
 */
function ConversationHeader({
  conversation, conversations, onBack, onConversationChange, onShowInfo,
  search, onSearchChange, onSearchNavigate,
}) {
  const [searchOpen, setSearchOpen] = useState(false);
  const name = getConversationName(conversation);
  const isGroup = conversation.type === 'group';
  const showTabs = conversations.length > 1 && !conversation.combined;

  const detail = isGroup
    ? plural(conversation.participants?.length, 'other person', 'other people')
    : conversation.identity_value || getPlatformName(conversation.platform);

  const toggleSearch = () => {
    if (searchOpen) onSearchChange('');
    setSearchOpen(!searchOpen);
  };

  return (
    <header className={styles.header}>
      <div className={styles.top}>
        <BackButton label="Back to conversations" onClick={onBack} />
        <button
          type="button"
          className={styles.contact}
          onClick={onShowInfo}
          title={isGroup ? 'Show group info' : 'Show contact info'}
        >
          <Avatar
            name={name}
            isGroup={isGroup}
            photoUrl={isGroup ? conversation.group_photo_url : conversation.contact_photo_url}
            size={38}
          />
          <span className={styles.names}>
            <span className={styles.name} dir="auto">{name}</span>
            {!showTabs && (
              <span className={styles.detail}>
                <PlatformIcon platform={conversation.platform} size="xs" />
                {detail}
              </span>
            )}
          </span>
        </button>
        <IconButton
          icon="search"
          label="Search in conversation"
          aria-pressed={searchOpen}
          onClick={toggleSearch}
        />
      </div>

      {showTabs && (
        <div className={styles.tabs}>
          {conversations.map((conv) => (
            <PlatformTab
              key={conv.id}
              platform={conv.platform}
              identityValue={conv.identity_value}
              messageCount={conv.message_count}
              isSelected={conv.id === conversation.id}
              onClick={() => onConversationChange(conv.id)}
            />
          ))}
        </div>
      )}

      {searchOpen && (
        <SearchBar
          search={search}
          onChange={onSearchChange}
          onNavigate={onSearchNavigate}
          onClose={toggleSearch}
        />
      )}
    </header>
  );
}

export default ConversationHeader;
