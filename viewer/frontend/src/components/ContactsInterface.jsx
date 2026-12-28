import { useCallback, useEffect, useState } from 'react';
import {
  consolidateContacts, exportAllContactsVCF, getSuggestedMatches, getWeaverStatus, listContacts,
  regenerateSuggestedMatches, syncFromWeaver,
} from '../services/api';
import { useSettings } from '../contexts/SettingsContext';
import { useLoad } from '../hooks/useLoad';
import { usePagedList } from '../hooks/usePagedList';
import { useUrlFilters } from '../hooks/useUrlFilters';
import { countMessages, getContactName } from '../utils/contacts';
import { formatRelativeTime } from '../utils/dateFormat';
import { plural } from '../utils/format';
import { CONTACT_SOURCE_OPTIONS, PLATFORM_OPTIONS } from '../utils/platformTheme';
import { describeWeaverUpdate } from '../utils/weaver';
import ContactDetail from './contacts/ContactDetail';
import { SuggestedMatches } from './contacts/SuggestedMatches';
import Avatar from './ui/Avatar';
import { ConfirmDialog } from './ui/Dialog';
import { SearchField } from './ui/Field';
import { ListDetail, ListHeader, ListRow, PagedRows } from './ui/ListDetail';
import { FilterMenu, Menu, MenuItem, SortMenu } from './ui/Menu';
import Notice from './ui/Notice';
import { EmptyState } from './ui/StateView';

const SORT_OPTIONS = [
  { value: 'message_count', label: 'Most messages' },
  { value: 'alphabetical', label: 'Name' },
  { value: 'identity_count', label: 'Most identities' },
];

const HAS_MESSAGES = 'hasMessages';
const MESSAGE_OPTIONS = [{ value: HAS_MESSAGES, label: 'Only with messages' }];

/**
 * All contacts, next to the selected one.
 *
 * @param {string} contactId - Contact to show, from the URL
 * @param {Object} urlFilters - Filters and sort order from the URL
 * @param {function} onContactChange - Callback when a contact is selected
 * @param {function} onFiltersChange - Callback when filters or sort order change
 * @param {number} dataVersion - Changes when messages or contacts did
 * @param {function} onDataChange - Callback when contacts were changed here
 * @param {function} onOpenExports - Goes to the exports
 */
function ContactsInterface({
  contactId, urlFilters, onContactChange, onFiltersChange, dataVersion, onDataChange, onOpenExports,
}) {
  const { messageCountFilter } = useSettings();
  const { filters, setFilters, search, setSearch } = useUrlFilters(urlFilters, onFiltersChange);
  const { sort, platforms, hasMessages, search: query } = filters;
  const sortsByMessages = sort === 'message_count';

  const fetchPage = useCallback(({ limit, offset }) => listContacts({
    search: query,
    platform: platforms.join(','),
    hasMessages,
    sort,
    messageCountType: sortsByMessages ? messageCountFilter : undefined,
    offset,
    limit,
  }), [query, platforms, hasMessages, sort, sortsByMessages, messageCountFilter]);
  const list = usePagedList(fetchPage, dataVersion);

  // Contacts that may be the same person
  const [suggestions, setSuggestions] = useState([]);
  const loadSuggestions = useCallback(async () => {
    const { items } = await getSuggestedMatches();
    setSuggestions(items || []);
    return items || [];
  }, []);
  useEffect(() => {
    // They are optional, so an error is not worth interrupting for
    loadSuggestions().catch((err) => console.error('Failed to load suggestions:', err));
  }, [loadSuggestions, dataVersion]);

  // The result of the last action: {tone, text}
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);
  const weaver = useLoad(getWeaverStatus, dataVersion);
  const [confirmingMerge, setConfirmingMerge] = useState(false);

  const removeSuggestion = ({ id }) =>
    setSuggestions((prev) => prev.filter((suggestion) => suggestion.id !== id));

  const handleMatchMerged = (suggestion, merged) => {
    removeSuggestion(suggestion);
    // The open contact may be the one that is gone
    if ([suggestion.contact_a?.id, suggestion.contact_b?.id].includes(contactId)) {
      onContactChange(merged.id);
    }
    onDataChange();
  };

  const handleFindDuplicates = async () => {
    setBusy(true);
    setNotice(null);
    try {
      await regenerateSuggestedMatches();
      const found = await loadSuggestions();
      setNotice({
        text: found.length ? `Found ${plural(found.length, 'possible duplicate')}.` : 'No duplicates found.',
      });
    } catch (err) {
      setNotice({ tone: 'error', text: `Couldn't look for duplicates. ${err.message}` });
    } finally {
      setBusy(false);
    }
  };

  const handleUpdateFromWeaver = async () => {
    setBusy(true);
    setNotice(null);
    try {
      const result = await syncFromWeaver();
      setNotice(describeWeaverUpdate(result));
      // The open contact may be one that is gone
      if (result.contacts_merged) onContactChange(null);
      onDataChange();
    } catch (err) {
      setNotice({ tone: 'error', text: `Couldn't update from Weaver. ${err.message}` });
    } finally {
      setBusy(false);
    }
  };

  const handleMergeSameNames = async () => {
    const { contacts_merged: merged } = await consolidateContacts();
    setNotice({
      text: merged ? `Merged ${plural(merged, 'contact')}.` : 'No contacts have the same name.',
    });
    if (!merged) return;
    onContactChange(null);
    onDataChange();
  };

  const isFiltered = query || platforms.length > 0 || hasMessages;
  const empty = isFiltered
    ? { title: 'No matches' }
    : {
      icon: 'people',
      title: 'No contacts yet',
      action: { label: 'Import', onClick: onOpenExports },
    };

  const renderRow = (contact) => (
    <ListRow
      avatar={
        <Avatar name={contact.display_name} photoUrl={contact.photo_url} isMe={contact.is_me} />
      }
      name={getContactName(contact)}
      time={contact.last_message_at && formatRelativeTime(contact.last_message_at)}
      subtitle={sortsByMessages
        ? plural(countMessages(contact, messageCountFilter), 'message')
        : plural(contact.identities?.length, 'identity', 'identities')}
      platforms={contact.platforms}
      selected={contact.id === contactId}
      onClick={() => onContactChange(contact.id)}
    />
  );

  const sidebar = (
    <>
      <ListHeader
        title="Contacts"
        count={list.total}
        actions={
          <>
            <FilterMenu
              sections={[
                {
                  title: 'Platform',
                  options: weaver.data?.connected || platforms.includes('weaver')
                    ? CONTACT_SOURCE_OPTIONS
                    : PLATFORM_OPTIONS,
                  selected: platforms,
                  onChange: (value) => setFilters({ platforms: value }),
                },
                {
                  title: 'Messages',
                  options: MESSAGE_OPTIONS,
                  selected: hasMessages ? [HAS_MESSAGES] : [],
                  onChange: (value) => setFilters({ hasMessages: value.length > 0 }),
                },
              ]}
            />
            <SortMenu
              options={SORT_OPTIONS}
              value={sort}
              onChange={(value) => setFilters({ sort: value })}
            />
            <Menu icon="more" label="More actions" busy={busy}>
              <MenuItem icon="people" onSelect={handleFindDuplicates}>Find duplicates</MenuItem>
              <MenuItem icon="merge" onSelect={() => setConfirmingMerge(true)}>
                Merge same names
              </MenuItem>
              {weaver.data?.connected && (
                <MenuItem icon="refresh" onSelect={handleUpdateFromWeaver}>
                  Update from Weaver
                </MenuItem>
              )}
              <MenuItem icon="download" onSelect={exportAllContactsVCF}>
                Export all as vCard
              </MenuItem>
            </Menu>
          </>
        }
      >
        <SearchField value={search} onChange={setSearch} label="Search contacts" />
        {notice && (
          <Notice
            tone={notice.tone}
            action={{ label: 'Dismiss', onClick: () => setNotice(null) }}
          >
            {notice.text}
          </Notice>
        )}
      </ListHeader>
      <PagedRows
        list={list}
        noun="contacts"
        empty={empty}
        before={
          <SuggestedMatches
            suggestions={suggestions}
            onMerged={handleMatchMerged}
            onRejected={removeSuggestion}
          />
        }
        renderRow={renderRow}
      />
    </>
  );

  return (
    <ListDetail sidebar={sidebar} showDetail={Boolean(contactId)}>
      {contactId ? (
        <ContactDetail
          key={contactId}
          contactId={contactId}
          dataVersion={dataVersion}
          suggestions={suggestions}
          onMatchMerged={handleMatchMerged}
          onMatchRejected={removeSuggestion}
          onContactChange={onContactChange}
          onDataChange={onDataChange}
        />
      ) : (
        <EmptyState icon="person" title="Select a contact" />
      )}
      {confirmingMerge && (
        <ConfirmDialog
          title="Merge contacts with the same name?"
          confirmLabel="Merge all"
          onConfirm={handleMergeSameNames}
          onClose={() => setConfirmingMerge(false)}
        >
          All contacts with exactly the same name become one. Different people can share a name:
          to undo a merge, you have to split off each identity by hand.
        </ConfirmDialog>
      )}
    </ListDetail>
  );
}

export default ContactsInterface;
