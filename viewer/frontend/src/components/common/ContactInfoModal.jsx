import { useCallback, useEffect, useState } from 'react';
import { getContact } from '../../services/api';
import { formatDateShort } from '../../utils/dateFormat';
import { getContactName } from '../../utils/contacts';
import IdentityGroups from '../contacts/IdentityGroups';
import NameForm from '../contacts/NameForm';
import Avatar from '../ui/Avatar';
import { Button } from '../ui/Button';
import Dialog from '../ui/Dialog';
import { Group, Row } from '../ui/Group';
import { ErrorState, ListSkeleton } from '../ui/StateView';
import MergeModal from './MergeModal';
import styles from '../../styles/Contacts.module.css';

/**
 * The contact of a one-to-one conversation.
 *
 * @param {Object} conversation
 * @param {string} name - Shown if the conversation has no contact
 * @param {function} onContactUpdated - Called when the contact was renamed or merged
 */
function ContactInfoModal({ conversation, name, onClose, onContactUpdated }) {
  const contactId = conversation.contact_id;
  const [contact, setContact] = useState(null);
  const [error, setError] = useState(null);
  const [editing, setEditing] = useState(false);
  const [merging, setMerging] = useState(false);

  const load = useCallback(() => {
    if (!contactId) return;
    setError(null);
    getContact(contactId).then(setContact).catch((err) => setError(err.message));
  }, [contactId]);
  useEffect(load, [load]);

  // Leaving the tab closes this
  const showContact = () => {
    window.location.hash = `contacts?${new URLSearchParams({ contact: contactId })}`;
  };

  const renderContact = () => {
    if (!contactId) {
      return (
        <Group>
          <Row label="Identity" value={conversation.identity_value || 'Unknown'} />
        </Group>
      );
    }
    if (error) return <ErrorState title="Couldn't load the contact" error={error} onRetry={load} />;
    if (!contact) return <ListSkeleton rows={3} />;
    return (
      <>
        {editing ? (
          <NameForm
            contact={contact}
            onCancel={() => setEditing(false)}
            onSaved={(newName) => {
              setContact({ ...contact, display_name: newName });
              setEditing(false);
              onContactUpdated();
            }}
          />
        ) : (
          <div className={styles.dialogActions}>
            <Button variant="primary" onClick={showContact}>Show in Contacts</Button>
            {!contact.is_me && (
              <>
                <Button onClick={() => setEditing(true)}>Edit name</Button>
                <Button onClick={() => setMerging(true)}>Merge</Button>
              </>
            )}
          </div>
        )}
        <IdentityGroups contact={contact} />
        <Group title="Messages">
          <Row label="Total" value={(contact.message_count || 0).toLocaleString()} />
          {contact.first_message_at && (
            <Row label="First" value={formatDateShort(contact.first_message_at)} />
          )}
          {contact.last_message_at && (
            <Row label="Last" value={formatDateShort(contact.last_message_at)} />
          )}
        </Group>
      </>
    );
  };

  return (
    <Dialog title="Contact info" onClose={onClose}>
      <div className={styles.dialogHeader}>
        <Avatar
          name={contact?.display_name || name}
          photoUrl={contact?.photo_url || conversation.contact_photo_url}
          isMe={contact?.is_me}
          size={64}
        />
        <h3 className={styles.dialogName} dir="auto">{contact ? getContactName(contact) : name}</h3>
      </div>
      {renderContact()}
      {merging && (
        <MergeModal
          sourceContact={contact}
          onClose={() => setMerging(false)}
          onMerged={() => {
            onClose();
            onContactUpdated();
          }}
        />
      )}
    </Dialog>
  );
}

export default ContactInfoModal;
