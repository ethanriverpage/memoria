import { useEffect, useState } from 'react';
import {
  claimIdentityAsMe, exportContactVCF, getContact, setContactAsMe, unmergeIdentity,
} from '../../services/api';
import { useSettings } from '../../contexts/SettingsContext';
import { formatDateShort } from '../../utils/dateFormat';
import { filterConversations, getContactName } from '../../utils/contacts';
import { plural } from '../../utils/format';
import { getPlatformName } from '../../utils/platformTheme';
import MergeModal from '../common/MergeModal';
import { PlatformIcon } from '../common/PlatformIcon';
import Avatar from '../ui/Avatar';
import { Button } from '../ui/Button';
import { ConfirmDialog } from '../ui/Dialog';
import { Group, Row } from '../ui/Group';
import { BackButton } from '../ui/ListDetail';
import { Menu, MenuItem } from '../ui/Menu';
import { ErrorState, ListSkeleton } from '../ui/StateView';
import IdentityGroups from './IdentityGroups';
import NameForm from './NameForm';
import { ContactMatches } from './SuggestedMatches';
import styles from '../../styles/Contacts.module.css';

// Conversations to show before "Show all"
const SHORT_LIST = 6;

/** The conversations with a contact, one-to-one and busy ones first. */
function ConversationGroup({ conversations }) {
  const [showAll, setShowAll] = useState(false);
  if (conversations.length === 0) return null;

  const sorted = [...conversations].sort(
    (a, b) => a.is_group - b.is_group || (b.message_count || 0) - (a.message_count || 0)
  );
  const visible = showAll ? sorted : sorted.slice(0, SHORT_LIST);
  return (
    <Group
      title="Conversations"
      accessory={visible.length < sorted.length && (
        <Button variant="plain" onClick={() => setShowAll(true)}>Show all {sorted.length}</Button>
      )}
    >
      {visible.map((conversation) => (
        <Row
          key={conversation.id}
          leading={<PlatformIcon platform={conversation.platform} decorative />}
          label={getPlatformName(conversation.platform)}
          detail={conversation.is_group
            ? `Group of ${conversation.participant_count}`
            : 'Direct messages'}
          value={plural(conversation.message_count, 'message')}
          onClick={() => {
            window.location.hash = `viewer?${new URLSearchParams({ conversation: conversation.id })}`;
          }}
        />
      ))}
    </Group>
  );
}

/** How much was sent and when. */
function ActivityGroup({ contact }) {
  return (
    <Group title="Activity">
      <Row
        label={contact.is_me ? 'Messages from you' : 'Messages from them'}
        value={(contact.messages_sent || 0).toLocaleString()}
      />
      {!contact.is_me && (
        <Row
          label="Messages from you in their conversations"
          value={(contact.messages_received || 0).toLocaleString()}
        />
      )}
      <Row label="Photos, videos and files" value={(contact.media_count || 0).toLocaleString()} />
      {contact.first_message_at && (
        <Row label="First message" value={formatDateShort(contact.first_message_at)} />
      )}
      {contact.last_message_at && (
        <Row label="Last message" value={formatDateShort(contact.last_message_at)} />
      )}
    </Group>
  );
}

/**
 * A contact with everything that belongs to it.
 *
 * @param {string} contactId
 * @param {number} dataVersion - Changes when messages or contacts did
 * @param {Array} suggestions - Possible duplicates of any contacts
 * @param {function} onMatchMerged - Called with a suggestion and the merged contact
 * @param {function} onMatchRejected - Called with a suggestion
 * @param {function} onContactChange - Opens another contact, or none
 * @param {function} onDataChange - Called after changing contacts
 */
function ContactDetail({
  contactId, dataVersion, suggestions, onMatchMerged, onMatchRejected, onContactChange, onDataChange,
}) {
  const { messageCountFilter } = useSettings();
  const [contact, setContact] = useState(null);
  const [error, setError] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const [editing, setEditing] = useState(false);
  const [merging, setMerging] = useState(false);
  // Props of the open ConfirmDialog
  const [confirmation, setConfirmation] = useState(null);

  // Keep showing the contact while it is loaded again
  useEffect(() => {
    let current = true;
    setError(null);
    getContact(contactId)
      .then((data) => current && setContact(data))
      .catch((err) => {
        if (!current) return;
        setContact(null);
        setError(err.message);
      });
    return () => {
      current = false;
    };
  }, [contactId, dataVersion, attempt]);

  const showResult = (changed) => {
    onContactChange(changed.id);
    onDataChange();
  };

  const confirmSetAsMe = () => setConfirmation({
    title: `Is ${getContactName(contact)} you?`,
    confirmLabel: 'This is me',
    text: 'Messages from this contact will show as sent by you. If another contact is marked as you, they are merged.',
    onConfirm: async () => showResult(await setContactAsMe(contact.id)),
  });
  const confirmClaim = (identity) => setConfirmation({
    title: `Is ${identity.value} you?`,
    confirmLabel: 'This is me',
    text: 'It moves to your own contact, and its messages will show as sent by you.',
    onConfirm: async () => showResult(await claimIdentityAsMe(identity.id)),
  });
  const confirmSplit = (identity) => setConfirmation({
    title: `Split off ${identity.value}?`,
    confirmLabel: 'Split off',
    text: 'It becomes a contact of its own, with its messages.',
    onConfirm: async () => showResult(await unmergeIdentity(contact.id, identity.id)),
  });

  const renderIdentityActions = (identity) => !contact.is_me && (
    <Menu icon="more" label={`Actions for ${identity.value}`}>
      <MenuItem icon="person" onSelect={() => confirmClaim(identity)}>This is me</MenuItem>
      {contact.identities.length > 1 && (
        <MenuItem icon="split" onSelect={() => confirmSplit(identity)}>
          Split into new contact
        </MenuItem>
      )}
    </Menu>
  );

  const renderHeader = () => (
    <div className={styles.header}>
      <Avatar
        name={contact.display_name}
        photoUrl={contact.photo_url}
        isMe={contact.is_me}
        size={64}
      />
      <div className={styles.heading}>
        {editing ? (
          <NameForm
            contact={contact}
            onCancel={() => setEditing(false)}
            onSaved={(name) => {
              setContact({ ...contact, display_name: name });
              setEditing(false);
              onDataChange();
            }}
          />
        ) : (
          <>
            <h2 className={styles.name} dir="auto">{getContactName(contact)}</h2>
            <span className={styles.secondary}>
              {contact.is_me && 'This is you. '}{plural(contact.message_count, 'message')}
            </span>
          </>
        )}
      </div>
      {!editing && (
        <div className={styles.actions}>
          <Button onClick={() => setEditing(true)}>Edit name</Button>
          <Menu icon="more" label="More actions">
            {contact.is_me ? (
              <MenuItem icon="person" onSelect={() => setMerging(true)}>
                Choose my contact
              </MenuItem>
            ) : (
              <>
                <MenuItem icon="merge" onSelect={() => setMerging(true)}>
                  Merge with another contact
                </MenuItem>
                <MenuItem icon="person" onSelect={confirmSetAsMe}>This is me</MenuItem>
              </>
            )}
            <MenuItem
              icon="download"
              onSelect={() => exportContactVCF(contact.id, contact.display_name)}
            >
              Export as vCard
            </MenuItem>
          </Menu>
        </div>
      )}
    </div>
  );

  let content;
  if (error) {
    content = (
      <ErrorState
        title="Couldn't load this contact"
        error={error}
        onRetry={() => setAttempt(attempt + 1)}
      />
    );
  } else if (!contact) {
    content = <ListSkeleton rows={4} />;
  } else {
    content = (
      <>
        {renderHeader()}
        <ContactMatches
          suggestions={suggestions}
          contactId={contact.id}
          onMerged={onMatchMerged}
          onRejected={onMatchRejected}
        />
        <ConversationGroup
          conversations={filterConversations(contact.conversations, messageCountFilter)}
        />
        <IdentityGroups contact={contact} renderActions={renderIdentityActions} />
        <ActivityGroup contact={contact} />
      </>
    );
  }

  return (
    <div className={styles.detail}>
      <div className={styles.backRow}>
        <BackButton label="Back to contacts" onClick={() => onContactChange(null)} />
      </div>
      <div className={styles.column}>{content}</div>
      {merging && (
        <MergeModal
          sourceContact={contact}
          onClose={() => setMerging(false)}
          onMerged={(targetId) => showResult({ id: targetId })}
        />
      )}
      {confirmation && (
        <ConfirmDialog {...confirmation} onClose={() => setConfirmation(null)}>
          {confirmation.text}
        </ConfirmDialog>
      )}
    </div>
  );
}

export default ContactDetail;
