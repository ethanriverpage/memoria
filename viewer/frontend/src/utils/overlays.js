/**
 * Choosing which overlay belongs to which Snapchat video.
 *
 * `chosen` has an entry for each video: the number of its overlay, null for none, or
 * undefined as long as nothing is chosen.
 */

/** Choose an overlay for a video. It is taken from the video that had it before. */
export function chooseOverlay(chosen, video, overlay) {
  return chosen.map((current, i) => {
    if (i === video) return overlay;
    return overlay !== null && current === overlay ? undefined : current;
  });
}

/**
 * What to save, or null if something is still to be chosen. Videos have no overlay once all
 * overlays are used.
 */
export function getMatches(chosen, overlayCount) {
  const used = chosen.filter((overlay) => Number.isInteger(overlay)).length;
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
