import { plural } from './format';

/** The notice about an update from Weaver: {tone, text}. */
export function describeWeaverUpdate(result) {
  const parts = [
    `${plural(result.contacts_created, 'contact')} added`,
    `${result.contacts_updated.toLocaleString()} matched`,
    result.contacts_merged > 0 && `${result.contacts_merged.toLocaleString()} merged`,
    result.matches_suggested > 0 && plural(result.matches_suggested, 'possible duplicate'),
    result.errors > 0 && `${result.errors.toLocaleString()} failed`,
  ].filter(Boolean);
  return { tone: result.errors > 0 ? 'error' : 'info', text: `Weaver: ${parts.join(', ')}.` };
}
