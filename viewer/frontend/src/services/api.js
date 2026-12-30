/**
 * API client for Messages Archive backend.
 * 
 * API v2.0 - Multi-platform message archive with unified contacts.
 */

const API_BASE_URL = import.meta.env.VITE_API_URL || '/api';

// Base URL for direct API access (used for media files)
export const API_HOST = import.meta.env.VITE_API_HOST || '';

/** Sent to the window when the server wants the password again. */
export const SIGNED_OUT = 'memoria:signed-out';

/**
 * Handle API response and errors.
 */
async function handleResponse(response) {
  if (response.status === 401) {
    window.dispatchEvent(new Event(SIGNED_OUT));
  }
  if (!response.ok) {
    // Not JSON if the server itself is down and a proxy answers
    const error = await response.json().catch(() => ({
      detail: `The server isn't responding (HTTP ${response.status}).`,
    }));
    // Handle nested error structure: {detail: {error: {message: "..."}}}
    const detail = error.detail;
    let message;
    if (typeof detail === 'string') {
      message = detail;
    } else if (Array.isArray(detail)) {
      // Validation errors
      message = detail.map((item) => item.msg).join('; ');
    } else if (detail?.error?.message) {
      message = detail.error.message;
    } else if (error.error?.message) {
      message = error.error.message;
    } else {
      message = `HTTP ${response.status}`;
    }
    throw new Error(message);
  }
  return response.json();
}

// ============================================================================
// Sign-in
// ============================================================================

/**
 * @returns {Promise<{login_required: boolean, signed_in: boolean}>}
 */
export async function getSignInStatus() {
  return handleResponse(await fetch(`${API_BASE_URL}/auth/status`));
}

export async function signIn(password) {
  return handleResponse(await fetch(`${API_BASE_URL}/auth/sign-in`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ password }),
  }));
}

export async function signOut() {
  return handleResponse(await fetch(`${API_BASE_URL}/auth/sign-out`, { method: 'POST' }));
}

// ============================================================================
// Conversations
// ============================================================================

/**
 * Transform raw message from API to frontend format.
 */
function transformMessage(msg) {
  return {
    ...msg,
    sender_name: msg.sender?.display_name || 'Unknown',
    sender: msg.sender?.display_name || 'Unknown',
    sender_id: msg.sender?.contact_id || msg.sender?.identity_id || null,
    is_from_me: msg.sender?.is_me || false,
    text: msg.content,
    message_type: msg.type,
  };
}

/**
 * Normalize conversation object from API to frontend format.
 * Adds camelCase aliases and ensures consistent property names.
 */
function normalizeConversation(conv) {
  return {
    ...conv,
    // Ensure id is always the primary identifier (no legacy fallbacks needed)
    id: conv.id,
    // Add camelCase aliases for snake_case properties
    contactName: conv.contact_name,
    contactId: conv.contact_id,
    groupName: conv.group_name,
    identityValue: conv.identity_value,
    // Computed display name for convenience
    displayName: conv.contact_name || conv.group_name || conv.identity_value,
  };
}

/**
 * Check if a contact's conversations are shown as one: only if all are iMessage
 * (one contact with several phone numbers or emails).
 */
function isCombined(details) {
  const conversations = details.platform_conversations || [];
  return conversations.length > 1 && conversations.every((c) => c.platform === 'imessage');
}

async function fetchMessages(conversationId, combined, params) {
  const query = new URLSearchParams(params);
  if (combined) query.set('include_contact_conversations', 'true');
  const response = await fetch(
    `${API_BASE_URL}/conversations/${encodeURIComponent(conversationId)}/messages?${query}`
  );
  return handleResponse(response);
}

/**
 * Get a conversation with its newest messages, or those around one message.
 * @param {string} conversationId - The conversation ID
 * @param {Object} options
 * @param {number} options.limit - Number of messages to fetch
 * @param {string} options.around - Message ID to center on
 * @returns {Promise<Object>} The conversation with messages (oldest first), whether it is
 *   combined, and olderCursor and newerCursor (null at either end)
 */
export async function getConversation(conversationId, { limit = 50, around = null } = {}) {
  const response = await fetch(
    `${API_BASE_URL}/conversations/${encodeURIComponent(conversationId)}`
  );
  const details = await handleResponse(response);
  const combined = isCombined(details);
  const data = await fetchMessages(conversationId, combined, { limit, ...(around && { around }) });
  const messages = data.items.map(transformMessage);
  // Pages are newest first, except around a message (if it exists)
  if (!around || !messages.some((message) => message.id === around)) {
    messages.reverse();
  }
  
  return normalizeConversation({
    ...details,
    messages,
    combined,
    total_messages: combined
      ? details.platform_conversations.reduce((sum, c) => sum + c.message_count, 0)
      : details.message_count || 0,
    olderCursor: data.next_cursor,
    newerCursor: data.newer_cursor,
  });
}

/**
 * Fetch the next messages of a conversation.
 * @param {Object} conversation - Conversation from getConversation
 * @param {string} direction - 'older' or 'newer'
 * @param {number} limit - Number of messages to fetch
 * @returns {Promise<{messages: Array, cursor: string|null}>} Messages, oldest first
 */
export async function fetchMoreMessages(conversation, direction, limit = 50) {
  const data = await fetchMessages(conversation.id, conversation.combined, {
    limit,
    direction,
    cursor: direction === 'older' ? conversation.olderCursor : conversation.newerCursor,
  });
  return { messages: data.items.map(transformMessage).reverse(), cursor: data.next_cursor };
}

/**
 * Find the newest messages in a conversation that contain some text.
 * @param {Object} conversation - Conversation from getConversation
 * @param {string} query - Text to find
 * @returns {Promise<{ids: string[], hasMore: boolean}>} Message IDs, oldest first
 */
export async function searchConversation(conversation, query) {
  const data = await fetchMessages(conversation.id, conversation.combined, {
    limit: 100,
    search: query,
  });
  return { ids: data.items.map((message) => message.id).reverse(), hasMore: data.has_more };
}

/**
 * List all conversations.
 * @param {string} search - Optional search filter for participants/chat name
 * @param {number} limit - Maximum number of results
 * @param {string} sort - Sort order: 'recent' or 'alphabetical'
 * @param {string} platform - Optional platform filter
 * @param {string} type - Optional type filter: 'direct' or 'group'
 * @param {number} offset - Pagination offset
 * @param {boolean} groupByContact - Group direct conversations by contact (default true)
 */
export async function listConversations(search = '', limit = 50, sort = 'recent', platform = null, type = null, offset = 0, groupByContact = true) {
  const params = new URLSearchParams({ limit: String(limit), sort, offset: String(offset) });
  if (search) {
    params.append('search', search);
  }
  if (platform) {
    params.append('platform', platform);
  }
  if (type) {
    params.append('type', type);
  }
  if (groupByContact) {
    params.append('group_by_contact', 'true');
  }
  const response = await fetch(`${API_BASE_URL}/conversations?${params}`);
  const data = await handleResponse(response);
  
  // Normalize each conversation item for consistent property names
  return {
    ...data,
    items: (data.items || []).map(normalizeConversation),
  };
}

/**
 * Search the messages of all conversations, newest first.
 * @param {string} query - Words to find in any order, or a "phrase" in quotes
 * @param {Object} options
 * @param {string} options.platform - Only these platforms (comma-separated)
 * @param {string} options.contactId - Only conversations with this contact
 * @param {string} options.after - Only from this time on (ISO 8601)
 * @param {string} options.before - Only until this time (ISO 8601)
 * @param {string} options.cursor - next_cursor of the previous page
 * @param {number} options.limit
 * @returns {Promise<{items: Array, total: number, next_cursor: string|null}>}
 */
export async function searchMessages(query, options = {}) {
  const params = new URLSearchParams({ q: query, limit: String(options.limit || 50) });
  if (options.platform) params.append('platform', options.platform);
  if (options.contactId) params.append('contact_id', options.contactId);
  if (options.after) params.append('after', options.after);
  if (options.before) params.append('before', options.before);
  if (options.cursor) params.append('cursor', options.cursor);

  const data = await handleResponse(await fetch(`${API_BASE_URL}/search?${params}`));
  return { ...data, items: data.items.map((item) => ({ ...item, id: item.message_id })) };
}

// ============================================================================
// Stats & Health
// ============================================================================

/**
 * Get database statistics.
 */
export async function getStats() {
  const response = await fetch(`${API_BASE_URL}/stats`);
  return handleResponse(response);
}

// ============================================================================
// Contacts
// ============================================================================

/**
 * Get list of contacts with filtering options.
 * @param {Object} options - Filter options
 * @param {string} options.search - Search term for name/identity
 * @param {string} options.platform - Filter by platform (imessage, instagram, etc.)
 * @param {boolean} options.hasMessages - Only contacts with messages
 * @param {boolean} options.unresolved - Only contacts without display name
 * @param {string} options.messageCountType - Message count type for sorting: 'both', 'dm', 'group'
 * @param {number} options.offset - Pagination offset
 * @param {number} options.limit - Results per page
 */
export async function listContacts(options = {}) {
  const params = new URLSearchParams();
  if (options.search) params.append('search', options.search);
  if (options.platform) params.append('platform', options.platform);
  if (options.hasMessages) params.append('has_messages', 'true');
  if (options.unresolved) params.append('unresolved', 'true');
  if (options.sort) params.append('sort', options.sort);
  if (options.messageCountType && options.messageCountType !== 'both') {
    params.append('message_count_type', options.messageCountType);
  }
  if (options.offset) params.append('offset', String(options.offset));
  params.append('limit', String(options.limit || 50));
  
  const response = await fetch(`${API_BASE_URL}/contacts?${params}`);
  return handleResponse(response);
}

/**
 * Search contacts for autocomplete.
 * @param {string} query - Search query
 * @param {number} limit - Maximum results
 * @param {boolean} hasMedia - Only return contacts with media attachments
 */
export async function searchContacts(query, limit = 10, hasMedia = false) {
  const params = new URLSearchParams({
    q: query,
    limit: String(limit),
  });
  if (hasMedia) {
    params.append('has_media', 'true');
  }
  const response = await fetch(`${API_BASE_URL}/contacts/search?${params}`);
  return handleResponse(response);
}

/**
 * Get a single contact by ID.
 */
export async function getContact(contactId) {
  const response = await fetch(`${API_BASE_URL}/contacts/${contactId}`);
  return handleResponse(response);
}

/**
 * Update contact display name.
 */
export async function updateContact(contactId, updates) {
  const response = await fetch(`${API_BASE_URL}/contacts/${contactId}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(updates),
  });
  return handleResponse(response);
}

/**
 * Merge two contacts.
 */
export async function mergeContacts(sourceId, targetId) {
  const response = await fetch(`${API_BASE_URL}/contacts/merge`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ source_id: sourceId, target_id: targetId }),
  });
  return handleResponse(response);
}

/**
 * Unmerge an identity from a contact.
 */
export async function unmergeIdentity(contactId, identityId) {
  const response = await fetch(`${API_BASE_URL}/contacts/${contactId}/unmerge`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ identity_id: identityId }),
  });
  return handleResponse(response);
}

/**
 * Claim an identity as belonging to "Me".
 * Moves the identity from its current contact to the Me contact.
 * @param {string} identityId - Identity ID to claim
 */
export async function claimIdentityAsMe(identityId) {
  const response = await fetch(`${API_BASE_URL}/contacts/claim-as-me`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ identity_id: identityId }),
  });
  return handleResponse(response);
}

/**
 * Set a contact as "Me".
 * Designates the specified contact as the primary "Me" contact.
 * If another "Me" contact exists, its identities are merged into this contact.
 * @param {string} contactId - Contact ID to designate as Me
 */
export async function setContactAsMe(contactId) {
  const response = await fetch(`${API_BASE_URL}/contacts/${contactId}/set-as-me`, {
    method: 'POST',
  });
  return handleResponse(response);
}

/**
 * Get suggested contact matches for merging.
 */
export async function getSuggestedMatches() {
  const response = await fetch(`${API_BASE_URL}/contacts/suggested-matches`);
  return handleResponse(response);
}

/**
 * Accept a suggested contact match (merge contacts).
 * @param {string} suggestionId - Suggestion ID
 */
export async function acceptSuggestedMatch(suggestionId) {
  const response = await fetch(`${API_BASE_URL}/contacts/suggested-matches/${suggestionId}/accept`, {
    method: 'POST',
  });
  return handleResponse(response);
}

/**
 * Reject a suggested contact match.
 * @param {string} suggestionId - Suggestion ID
 */
export async function rejectSuggestedMatch(suggestionId) {
  const response = await fetch(`${API_BASE_URL}/contacts/suggested-matches/${suggestionId}/reject`, {
    method: 'POST',
  });
  return handleResponse(response);
}

/**
 * Regenerate suggested contact matches.
 * Scans all contacts and creates new suggestions.
 */
export async function regenerateSuggestedMatches() {
  const response = await fetch(`${API_BASE_URL}/contacts/suggested-matches/regenerate`, {
    method: 'POST',
  });
  return handleResponse(response);
}

/**
 * Consolidate contacts with exact same names.
 * Automatically merges all duplicate-name contacts.
 */
export async function consolidateContacts() {
  const response = await fetch(`${API_BASE_URL}/contacts/consolidate`, {
    method: 'POST',
  });
  return handleResponse(response);
}

/**
 * Get the connection to Weaver: {connected, url, last_synced_at}.
 */
export async function getWeaverStatus() {
  const response = await fetch(`${API_BASE_URL}/weaver`);
  return handleResponse(response);
}

/**
 * Connect to Weaver. Fails if it can't be read with the token.
 */
export async function connectWeaver(url, token) {
  const response = await fetch(`${API_BASE_URL}/weaver`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url, token }),
  });
  return handleResponse(response);
}

/**
 * Forget the address and token of Weaver.
 */
export async function disconnectWeaver() {
  const response = await fetch(`${API_BASE_URL}/weaver`, { method: 'DELETE' });
  return handleResponse(response);
}

/**
 * Update names, phones, emails and photos from Weaver.
 */
export async function syncFromWeaver() {
  const response = await fetch(`${API_BASE_URL}/weaver/sync`, { method: 'POST' });
  return handleResponse(response);
}

/**
 * Get the settings for Immich. The key is never included.
 *
 * @returns {Promise<{enabled: boolean, message: string|null, configured: boolean,
 *   url: string|null, concurrency: number, tag_platforms: boolean,
 *   from_environment: string[]}>} `from_environment` has the names of those that can't be
 *   changed here: url, key, concurrency and tag_platforms
 */
export async function getImmichSettings() {
  return handleResponse(await fetch(`${API_BASE_URL}/immich`));
}

/**
 * Connect to Immich. Fails if it doesn't accept the key, or the key may not do enough.
 * @param {string|null} url - Null if the environment has it
 */
export async function connectImmich(url, key) {
  return handleResponse(await fetch(`${API_BASE_URL}/immich`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url, key }),
  }));
}

/** @param {{concurrency?: number, tag_platforms?: boolean}} changes */
export async function updateImmichSettings(changes) {
  return handleResponse(await fetch(`${API_BASE_URL}/immich`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(changes),
  }));
}

/** Forget the address and key of Immich. */
export async function disconnectImmich() {
  return handleResponse(await fetch(`${API_BASE_URL}/immich`, { method: 'DELETE' }));
}

/**
 * Get merge history entries.
 * @param {Object} options - Filter options
 * @param {number} options.offset - Pagination offset
 * @param {number} options.limit - Results per page
 * @param {string} options.triggeredBy - Filter by 'import' or 'user'
 * @param {string} options.mergeType - Filter by merge type
 */
export async function getMergeHistory(options = {}) {
  const params = new URLSearchParams();
  if (options.offset) params.append('offset', String(options.offset));
  params.append('limit', String(options.limit || 50));
  if (options.triggeredBy) params.append('triggered_by', options.triggeredBy);
  if (options.mergeType) params.append('merge_type', options.mergeType);
  
  const response = await fetch(`${API_BASE_URL}/merge-history?${params}`);
  return handleResponse(response);
}

/**
 * Export all contacts as a VCF file.
 * Triggers a file download.
 */
export function exportAllContactsVCF() {
  // Create a link and trigger download
  const link = document.createElement('a');
  link.href = `${API_BASE_URL}/contacts/export.vcf`;
  link.download = 'contacts_export.vcf';
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
}

/**
 * Export a single contact as a VCF file.
 * Triggers a file download.
 * @param {string} contactId - Contact ID to export
 * @param {string} contactName - Contact name for filename
 */
export function exportContactVCF(contactId, contactName) {
  const link = document.createElement('a');
  link.href = `${API_BASE_URL}/contacts/${contactId}/export.vcf`;
  // Use contact name for filename, sanitized
  const safeName = (contactName || 'contact').replace(/[^a-zA-Z0-9]/g, '_');
  link.download = `${safeName}.vcf`;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
}

// ============================================================================
// All data
// ============================================================================

/**
 * Delete the messages, contacts, merges and settings. Exports and runs are kept.
 */
export async function clearData() {
  const response = await fetch(`${API_BASE_URL}/import/clear`, {
    method: 'POST',
  });
  return handleResponse(response);
}

// ============================================================================
// Settings
// ============================================================================

/**
 * Get all settings.
 */
export async function getSettings() {
  const response = await fetch(`${API_BASE_URL}/settings`);
  return handleResponse(response);
}

/**
 * Update settings.
 */
export async function updateSettings(updates) {
  const response = await fetch(`${API_BASE_URL}/settings`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(updates),
  });
  return handleResponse(response);
}

// ============================================================================
// Media Gallery
// ============================================================================

/**
 * Get media gallery items with filtering.
 * @param {Object} options - Filter options
 * @param {string} options.platform - Filter by platform
 * @param {string} options.type - Filter by type: 'photo' or 'video'
 * @param {string} options.contactId - Filter by contact ID
 * @param {string} options.search - Search by contact name
 * @param {string} options.dateFrom - ISO date string
 * @param {string} options.dateTo - ISO date string
 * @param {number} options.limit - Items per page
 * @param {number} options.offset - Pagination offset
 * @param {string} options.sort - 'newest' or 'oldest'
 */
export async function getMediaGallery(options = {}) {
  const params = new URLSearchParams();
  if (options.platform) params.append('platform', options.platform);
  if (options.type) params.append('type', options.type);
  if (options.contactId) params.append('contact_id', options.contactId);
  if (options.search) params.append('search', options.search);
  if (options.dateFrom) params.append('date_from', options.dateFrom);
  if (options.dateTo) params.append('date_to', options.dateTo);
  if (options.limit) params.append('limit', String(options.limit));
  if (options.offset) params.append('offset', String(options.offset));
  if (options.sort) params.append('sort', options.sort);

  const response = await fetch(`${API_BASE_URL}/media/gallery?${params}`);
  return handleResponse(response);
}

/**
 * Get media item details with message context.
 * @param {string} attachmentId - Attachment ID
 */
export async function getMediaDetail(attachmentId) {
  const response = await fetch(`${API_BASE_URL}/media/gallery/${attachmentId}`);
  return handleResponse(response);
}

/**
 * Get media statistics for filter badges.
 */
export async function getMediaStats() {
  const response = await fetch(`${API_BASE_URL}/media/gallery/stats`);
  return handleResponse(response);
}

// ============================================================================
// Runs of memoria
// ============================================================================

/**
 * @returns {Promise<{enabled: boolean, message: string|null, immich_configured: boolean,
 *   free_space: number|null, messages: {enabled: boolean, active: boolean, version: string|null}}>}
 *   `message` says why exports can't be processed. `messages` is about adding them to the
 *   viewer: whether that is possible, whether it is going on, and when the last time ended.
 */
export async function getRunsStatus() {
  return handleResponse(await fetch(`${API_BASE_URL}/runs/status`));
}

/**
 * The exports with what can be done with them, and what was done. Returns what is known
 * now: ask again while `checking` is true. Nothing is known yet of an export that
 * `is_checking`.
 * @param {boolean} refresh - Look into all of them again
 */
export async function getRunExports(refresh = false) {
  return handleResponse(await fetch(`${API_BASE_URL}/runs/exports?wait=false${refresh ? '&refresh=true' : ''}`));
}

/**
 * Runs, newest first.
 * @param {string} options.before - ID of the last run of the previous page
 */
export async function listRuns({ limit, before }) {
  const params = new URLSearchParams({ limit: String(limit) });
  if (before) params.set('before', before);
  return handleResponse(await fetch(`${API_BASE_URL}/runs?${params}`));
}

export async function getRun(id) {
  return handleResponse(await fetch(`${API_BASE_URL}/runs/${encodeURIComponent(id)}`));
}

export async function getRunProblems(id) {
  return handleResponse(await fetch(`${API_BASE_URL}/runs/${encodeURIComponent(id)}/problems`));
}

/** A page of the files with a problem: {total, files, unnamed}. Needs `shows_files` of the run. */
export async function getProblemFiles(id, reason, { limit, offset }) {
  const params = new URLSearchParams({ reason, limit: String(limit), offset: String(offset) });
  return handleResponse(await fetch(
    `${API_BASE_URL}/runs/${encodeURIComponent(id)}/problems/files?${params}`
  ));
}

/**
 * A page of the files that the archive check didn't find: {total, files}.
 * @param {'missing'|'unreadable'|'not_in_album'} kind
 */
export async function getCheckFiles(id, kind, { limit, offset }) {
  const params = new URLSearchParams({ kind, limit: String(limit), offset: String(offset) });
  return handleResponse(await fetch(
    `${API_BASE_URL}/runs/${encodeURIComponent(id)}/check/files?${params}`
  ));
}

export const getRunLogUrl = (id) => `${API_BASE_URL}/runs/${encodeURIComponent(id)}/log`;

/** In place of the ID of a run, for the overlays in output of the command line. */
export const OLDER_OUTPUT = 'older';

const getOverlaysUrl = (id) => `${API_BASE_URL}/runs/${encodeURIComponent(id)}/overlays`;

/**
 * The Snapchat videos of a run whose overlay isn't clear: {cases}, each with an `id`, when it
 * was `created`, its `messages`, and how many `videos` and `overlays` it has.
 */
export async function getOverlayCases(id) {
  return handleResponse(await fetch(getOverlaysUrl(id)));
}

/** @param {'videos'|'overlays'} kind */
export function getOverlayFileUrl(id, caseId, kind, number) {
  return `${getOverlaysUrl(id)}/${caseId}/${kind}/${number}`;
}

/**
 * Add the chosen overlays to the videos, which takes a few seconds. The answer has the run that
 * uploads them, if they are uploaded.
 * @param {Array<number|null>} overlays - For each video, the number of its overlay
 */
export async function matchOverlays(id, caseId, overlays) {
  return handleResponse(await fetch(`${getOverlaysUrl(id)}/${caseId}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ overlays }),
  }));
}

/**
 * Add a run of one export to the queue. Several exports in one run would share the
 * albums of the first one.
 *
 * @param {boolean} parts.messages - Add the messages to the viewer
 * @param {boolean} parts.process - Process the photos and videos
 * @param {boolean} parts.upload - Upload them to Immich
 * @param {boolean} parts.replace_messages - Delete all messages first
 */
export async function startRun(exportName, parts) {
  return handleResponse(await fetch(`${API_BASE_URL}/runs`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ exports: [exportName], ...parts }),
  }));
}

/** Upload the output of a run again, without processing. Returns the new run. */
export async function uploadAgain(id) {
  return handleResponse(await fetch(
    `${API_BASE_URL}/runs/${encodeURIComponent(id)}/upload-again`, { method: 'POST' }
  ));
}

/** Check whether the output of a run is in Immich. Returns the run. */
export async function startCheck(id) {
  return handleResponse(await fetch(
    `${API_BASE_URL}/runs/${encodeURIComponent(id)}/check`, { method: 'POST' }
  ));
}

export async function cancelCheck(id) {
  return handleResponse(await fetch(
    `${API_BASE_URL}/runs/${encodeURIComponent(id)}/check/cancel`, { method: 'POST' }
  ));
}

/** Look for extra copies of the output of a run in Immich. Returns the run. */
export async function findCopies(id) {
  return handleResponse(await fetch(
    `${API_BASE_URL}/runs/${encodeURIComponent(id)}/copies`, { method: 'POST' }
  ));
}

/**
 * Move the copies that were found to the trash of Immich. Returns the run.
 * @param {number} expected - What the user confirmed. Nothing is moved if it is another number.
 */
export async function moveCopies(id, expected) {
  return handleResponse(await fetch(`${API_BASE_URL}/runs/${encodeURIComponent(id)}/copies/move`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ expected }),
  }));
}

export async function cancelCopies(id) {
  return handleResponse(await fetch(
    `${API_BASE_URL}/runs/${encodeURIComponent(id)}/copies/cancel`, { method: 'POST' }
  ));
}

export async function cancelRun(id) {
  return handleResponse(await fetch(
    `${API_BASE_URL}/runs/${encodeURIComponent(id)}/cancel`, { method: 'POST' }
  ));
}

// ============================================================================
// What runs couldn't process
// ============================================================================

function buildIssueQuery({ kind, reason, platforms = [], exports: names = [], run, reviewed, limit, offset }) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries({ kind, reason, run, reviewed, limit, offset })) {
    if (value !== undefined && value !== null) params.set(key, String(value));
  }
  platforms.forEach((name) => params.append('platform', name));
  names.forEach((name) => params.append('export', name));
  return params;
}

/** How many issues there are by kind and reason, and what they can be filtered by. */
export async function getIssues(filters) {
  return handleResponse(await fetch(`${API_BASE_URL}/issues?${buildIssueQuery(filters)}`));
}

/** The runs with Snapchat overlays that the user has to match: {runs: [{run, count}]}. */
export async function getUnclearOverlays() {
  return handleResponse(await fetch(`${API_BASE_URL}/issues/overlays`));
}

/** A page of the files with an issue: {total, files}. Needs `shows_files`. */
export async function getIssueFiles(filters) {
  return handleResponse(await fetch(`${API_BASE_URL}/issues/files?${buildIssueQuery(filters)}`));
}

/** The URL of the file of an issue, as browsers can show it or as it is. */
export function getIssueUrl(id, isOriginal = false) {
  return `/api/issues/files/${encodeURIComponent(id)}${isOriginal ? '?original=true' : ''}`;
}

/** Mark issues as reviewed or not, by ID or all that match. Returns {ids} of those that changed. */
export async function reviewIssues({ ids, kind, reason, platforms, exports: names, run, reviewed }) {
  const body = ids
    ? { ids, reviewed }
    : { kind, reason, platform: platforms, export: names, run, reviewed };
  return handleResponse(await fetch(`${API_BASE_URL}/issues/reviewed`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }));
}

// ============================================================================
// Contact names in the captions in Immich
// ============================================================================

/**
 * @returns {Promise<{enabled: boolean, message: string|null, immich_configured: boolean,
 *   renamed: number, job: Object|null}>} `job` is the current or last one, `renamed` the
 *   number of captions that can be put back
 */
export async function getCaptions() {
  return handleResponse(await fetch(`${API_BASE_URL}/captions`));
}

/** @param {'preview'|'apply'|'undo'} action */
export async function startCaptions(action, matchNames = false) {
  return handleResponse(await fetch(`${API_BASE_URL}/captions`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action, match_names: matchNames }),
  }));
}

export async function cancelCaptions() {
  return handleResponse(await fetch(`${API_BASE_URL}/captions/cancel`, { method: 'POST' }));
}

/** Who gets a name, and who was left alone: {renames, unclear, unknown}. */
export async function getCaptionNames() {
  return handleResponse(await fetch(`${API_BASE_URL}/captions/names`));
}
