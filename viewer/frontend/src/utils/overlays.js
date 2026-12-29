/**
 * Choosing which overlay belongs to which Snapchat video.
 *
 * `chosen` has an entry for each video: the number of its overlay, null for none, or
 * undefined as long as nothing is chosen.
 */

/** Choose an overlay for a video. Others can have it too, such as a copy of the video. */
export function chooseOverlay(chosen, video, overlay) {
  return chosen.map((current, i) => (i === video ? overlay : current));
}

/**
 * What to save, or null if something is still to be chosen. Once all overlays are used, the
 * other videos have none unless one is chosen for them.
 */
export function getMatches(chosen, overlayCount) {
  const used = new Set(chosen.filter((overlay) => Number.isInteger(overlay))).size;
  if (used < overlayCount && chosen.includes(undefined)) return null;
  return chosen.map((overlay) => overlay ?? null);
}

/** Who sent the videos, and where, such as "You to carl and Hiking". */
export function describeOrigin(messages) {
  const [{ sender, is_sender: isMe }] = messages;
  const chats = [...new Set(
    messages.map(({ conversation, is_group: isGroup }) => (
      conversation || (isGroup ? 'a group chat' : 'someone')
    ))
  )];
  const names = new Intl.ListFormat('en').format(chats);
  if (isMe) return `You to ${names}`;
  const isDirect = messages.every(({ is_group: isGroup }) => !isGroup);
  return isDirect ? sender || names : `${sender || 'Someone'} in ${names}`;
}
