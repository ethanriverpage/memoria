/**
 * Theme context for managing dark/light mode.
 * 
 * Supports three modes:
 * - 'system': Follow OS preference
 * - 'light': Force light mode
 * - 'dark': Force dark mode
 */

import { createContext, useContext, useState, useEffect, useCallback } from 'react';
import { getSettings, updateSettings } from '../services/api';

const ThemeContext = createContext(null);

/**
 * Get the system's preferred color scheme.
 * @returns {'light' | 'dark'}
 */
function getSystemTheme() {
  if (typeof window !== 'undefined' && window.matchMedia) {
    return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
  return 'light';
}

/**
 * Apply theme to the document.
 * @param {'light' | 'dark'} effectiveTheme 
 */
function applyTheme(effectiveTheme) {
  document.documentElement.setAttribute('data-theme', effectiveTheme);
}

/**
 * Theme provider component.
 */
export function ThemeProvider({ children }) {
  // The user's preference: 'system', 'light', or 'dark'
  const [theme, setThemeState] = useState('system');
  // The actual applied theme: 'light' or 'dark'
  const [effectiveTheme, setEffectiveTheme] = useState(getSystemTheme);
  // Loading state
  const [loading, setLoading] = useState(true);

  // Calculate and apply effective theme
  const updateEffectiveTheme = useCallback((themePreference) => {
    // index.html reads this before the page is drawn
    localStorage.setItem('theme', themePreference);
    const effective = themePreference === 'system' ? getSystemTheme() : themePreference;
    setEffectiveTheme(effective);
    applyTheme(effective);
  }, []);

  // Load theme from API on mount
  useEffect(() => {
    async function loadTheme() {
      try {
        const settings = await getSettings();
        const savedTheme = settings.theme || 'system';
        setThemeState(savedTheme);
        updateEffectiveTheme(savedTheme);
      } catch (err) {
        console.error('Failed to load theme setting:', err);
        // Keep the theme that index.html applied
        const savedTheme = localStorage.getItem('theme') || 'system';
        setThemeState(savedTheme);
        updateEffectiveTheme(savedTheme);
      } finally {
        setLoading(false);
      }
    }
    loadTheme();
  }, [updateEffectiveTheme]);

  // Listen for system theme changes
  useEffect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;

    const mediaQuery = window.matchMedia('(prefers-color-scheme: dark)');
    
    const handleChange = () => {
      if (theme === 'system') {
        updateEffectiveTheme('system');
      }
    };

    // Modern browsers
    if (mediaQuery.addEventListener) {
      mediaQuery.addEventListener('change', handleChange);
      return () => mediaQuery.removeEventListener('change', handleChange);
    }
    // Legacy browsers
    mediaQuery.addListener(handleChange);
    return () => mediaQuery.removeListener(handleChange);
  }, [theme, updateEffectiveTheme]);

  // Set theme and persist to API. Throws if it could not be saved.
  const setTheme = useCallback(async (newTheme) => {
    setThemeState(newTheme);
    updateEffectiveTheme(newTheme);
    await updateSettings({ theme: newTheme });
  }, [updateEffectiveTheme]);

  const value = {
    theme,           // User preference: 'system' | 'light' | 'dark'
    effectiveTheme,  // Applied theme: 'light' | 'dark'
    setTheme,        // Function to change theme
    loading,         // Whether initial load is complete
  };

  return (
    <ThemeContext.Provider value={value}>
      {children}
    </ThemeContext.Provider>
  );
}

/**
 * Hook to access theme context.
 * @returns {{ theme: string, effectiveTheme: string, setTheme: function, loading: boolean }}
 */
export function useTheme() {
  const context = useContext(ThemeContext);
  if (!context) {
    throw new Error('useTheme must be used within a ThemeProvider');
  }
  return context;
}

export default ThemeContext;

