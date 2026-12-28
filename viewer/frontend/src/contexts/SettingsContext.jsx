/**
 * Settings context for managing application settings.
 * 
 * Provides access to user preferences like message count filter.
 */

import { createContext, useContext, useState, useEffect, useCallback } from 'react';
import { getSettings, updateSettings } from '../services/api';

const SettingsContext = createContext(null);

// Message count filter options
export const MESSAGE_COUNT_FILTERS = {
  BOTH: 'both',
  DM: 'dm',
  GROUP: 'group',
};

/**
 * Settings provider component.
 */
export function SettingsProvider({ children }) {
  // Message count filter: 'both', 'dm', or 'group'
  const [messageCountFilter, setMessageCountFilterState] = useState(MESSAGE_COUNT_FILTERS.BOTH);
  // Loading state
  const [loading, setLoading] = useState(true);

  // Load settings from API on mount
  useEffect(() => {
    async function loadSettings() {
      try {
        const settings = await getSettings();
        const savedFilter = settings.message_count_filter || MESSAGE_COUNT_FILTERS.BOTH;
        setMessageCountFilterState(savedFilter);
      } catch (err) {
        console.error('Failed to load settings:', err);
        // Default to 'both'
        setMessageCountFilterState(MESSAGE_COUNT_FILTERS.BOTH);
      } finally {
        setLoading(false);
      }
    }
    loadSettings();
  }, []);

  // Set message count filter and persist to API. Throws if it could not be saved.
  const setMessageCountFilter = useCallback(async (newFilter) => {
    setMessageCountFilterState(newFilter);
    await updateSettings({ message_count_filter: newFilter });
  }, []);

  const value = {
    messageCountFilter,
    setMessageCountFilter,
    loading,
  };

  return (
    <SettingsContext.Provider value={value}>
      {children}
    </SettingsContext.Provider>
  );
}

/**
 * Hook to access settings context.
 * @returns {{ messageCountFilter: string, setMessageCountFilter: function, loading: boolean }}
 */
export function useSettings() {
  const context = useContext(SettingsContext);
  if (!context) {
    throw new Error('useSettings must be used within a SettingsProvider');
  }
  return context;
}

export default SettingsContext;

