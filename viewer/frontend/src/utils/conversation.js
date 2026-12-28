/**
 * The name to show for a conversation.
 */
export function getConversationName(conversation) {
  // "Group Chat" is what the importer calls groups without a name
  if (conversation.group_name && conversation.group_name !== 'Group Chat') {
    return conversation.group_name;
  }
  return conversation.contact_name
    || conversation.participants?.join(', ')
    || conversation.identity_value
    || 'Unknown';
}
