import { MESSAGE_COUNT_FILTERS } from '../contexts/SettingsContext';

/** The name to show for a contact. */
export function getContactName(contact) {
  return contact?.display_name || 'Unknown';
}

const sumMessages = (conversations = []) =>
  conversations.reduce((sum, conversation) => sum + (conversation.message_count || 0), 0);

/** The conversations that count towards messages, according to the setting. */
export function filterConversations(conversations = [], filter) {
  if (filter === MESSAGE_COUNT_FILTERS.DM) return conversations.filter((c) => !c.is_group);
  if (filter === MESSAGE_COUNT_FILTERS.GROUP) return conversations.filter((c) => c.is_group);
  return conversations;
}

/** How many messages a contact has, according to the setting. */
export function countMessages(contact, filter) {
  const filteredCount = {
    [MESSAGE_COUNT_FILTERS.DM]: contact.dm_message_count,
    [MESSAGE_COUNT_FILTERS.GROUP]: contact.group_message_count,
  }[filter];
  // The API only has filtered counts when it sorts by them
  return filteredCount
    || sumMessages(filterConversations(contact.conversations, filter))
    || contact.message_count
    || 0;
}

/**
 * Identities grouped by platform, with those from an address book on their own.
 * Those only known from Weaver are in "weaver".
 */
export function groupIdentities(identities = []) {
  const groups = {};
  for (const identity of identities) {
    const isFromAddressBook = ['vcard', 'contacts'].includes(identity.source);
    let platform = isFromAddressBook ? 'vcard' : identity.platform || 'unknown';
    // Contacts from Weaver are read as vCards
    if (platform === 'vcard' && identity.in_weaver) platform = 'weaver';
    (groups[platform] ||= []).push(identity);
  }
  return Object.entries(groups);
}
