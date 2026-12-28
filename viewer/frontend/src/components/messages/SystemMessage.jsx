import styles from '../../styles/SystemMessage.module.css';

/**
 * System message component for displaying group events and system notifications.
 * Shows centered, muted text for actions like participant changes, name changes, etc.
 */
export function SystemMessage({ message }) {
  const actor = message.is_from_me
    ? 'You'
    : message.sender_name || message.sender || 'Someone';
  // The person it happened to, if the platform says so
  const target = message.raw_metadata?.target_name;
  const newName = message.raw_metadata?.new_name;

  // Format system action into readable text
  const getText = () => {
    switch (message.system_action) {
      case 'participant_added':
      case 'member_added':
        return target ? `${actor} added ${target} to the group` : 'Someone was added to the group';

      case 'participant_removed':
      case 'member_removed':
        return target
          ? `${actor} removed ${target} from the group`
          : 'Someone was removed from the group';

      case 'participant_left':
      case 'member_left':
        return `${actor} left the group`;

      case 'name_changed':
      case 'group_name_changed':
        return newName
          ? `${actor} named the group "${newName}"`
          : `${actor} removed the group name`;

      case 'photo_changed':
      case 'group_photo_changed':
        return 'Group photo was updated';

      case 'message_deleted':
        return 'A message was deleted';

      case 'message_unsent':
        return `${actor} unsent a message`;

      case 'call_started':
        return `${actor} started a call`;

      case 'call_ended':
        return 'Call ended';

      case 'video_chat_started':
        return `${actor} started a video chat`;

      case 'group_created':
        return `${actor} created this group`;

      default:
        // Fallback to message content if no recognized action
        // Return null if there's nothing meaningful to display
        return message.content || message.text || null;
    }
  };

  const text = getText();
  
  // Don't render anything if there's no meaningful text to display
  if (!text) {
    return null;
  }

  return (
    <p className={styles.systemMessage}>{text}</p>
  );
}

export default SystemMessage;
