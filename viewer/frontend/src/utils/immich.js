const CHOICES = [1, 2, 4, 8, 16];

/** The options for uploads at once, also with a number that isn't one of the usual ones. */
export function getConcurrencyOptions(current) {
  const numbers = CHOICES.includes(current) ? CHOICES : [...CHOICES, current];
  return [...numbers]
    .sort((a, b) => a - b)
    .map((number) => ({ value: String(number), label: String(number) }));
}

/**
 * What the page can do about the connection.
 *
 * @param {Object} settings - From getImmichSettings
 * @returns {'environment'|'incomplete'|'connected'|'form'} "incomplete" if the environment
 *   has a key without an address
 */
export function getConnectionState({ configured, from_environment: fromEnvironment }) {
  if (fromEnvironment.includes('key')) return configured ? 'environment' : 'incomplete';
  return configured ? 'connected' : 'form';
}
