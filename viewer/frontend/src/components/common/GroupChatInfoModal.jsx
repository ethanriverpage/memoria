import { formatDateShort } from '../../utils/dateFormat';
import { getConversationName } from '../../utils/conversation';
import { getPlatformName } from '../../utils/platformTheme';
import Avatar from '../ui/Avatar';
import Dialog from '../ui/Dialog';
import { Group, Row } from '../ui/Group';
import { PlatformIcon } from './PlatformIcon';
import styles from '../../styles/Contacts.module.css';

/**
 * The people in a group chat, linked to their contacts.
 */
function GroupChatInfoModal({ conversation, onClose }) {
  const name = getConversationName(conversation);
  const participants = conversation.participant_details
    || (conversation.participants || []).map((participant) => ({ display_name: participant }));
  const account = conversation.source_identity;

  // Leaving the tab closes this
  const showContact = (contactId) => {
    window.location.hash = `contacts?${new URLSearchParams({ contact: contactId })}`;
  };

  return (
    <Dialog title="Group info" onClose={onClose}>
      <div className={styles.dialogHeader}>
        <Avatar name={name} isGroup photoUrl={conversation.group_photo_url} size={64} />
        <h3 className={styles.dialogName} dir="auto">{name}</h3>
      </div>
      <Group title="People">
        {participants.map((participant, index) => (
          <Row
            key={participant.contact_id || index}
            leading={
              <Avatar name={participant.display_name} photoUrl={participant.photo_url} size={30} />
            }
            label={participant.display_name || 'Unknown'}
            onClick={participant.contact_id
              ? () => showContact(participant.contact_id)
              : undefined}
          />
        ))}
      </Group>
      <Group title="Messages">
        <Row
          label="Platform"
          value={
            <>
              <PlatformIcon platform={conversation.platform} size="xs" decorative />
              {getPlatformName(conversation.platform)}
            </>
          }
        />
        {/* "me" is what the importer uses if the export doesn't name the account */}
        {account?.identity_value && account.identity_value !== 'me' && (
          <Row label="Your account" value={account.display_name || account.identity_value} />
        )}
        <Row label="Total" value={(conversation.message_count || 0).toLocaleString()} />
        {conversation.first_message_at && (
          <Row label="First" value={formatDateShort(conversation.first_message_at)} />
        )}
        {conversation.last_message_at && (
          <Row label="Last" value={formatDateShort(conversation.last_message_at)} />
        )}
      </Group>
    </Dialog>
  );
}

export default GroupChatInfoModal;
