import { useState, useEffect, useCallback, useRef } from 'react';
import { ThemeProvider } from './contexts/ThemeContext';
import { SettingsProvider } from './contexts/SettingsContext';
import SettingsPanel from './components/SettingsPanel';
import ViewerInterface from './components/ViewerInterface';
import MediaInterface from './components/MediaInterface';
import ContactsInterface from './components/ContactsInterface';
import RunsInterface from './components/RunsInterface';
import IssuesInterface from './components/IssuesInterface';
import { useIssueCount } from './hooks/useIssueCount';
import { useNewMessages } from './hooks/useNewMessages';
import { TabBar } from './components/ui/Field';
import styles from './styles/App.module.css';

const TAB_OPTIONS = [
  { value: 'viewer', label: 'Messages' },
  { value: 'media', label: 'Media' },
  { value: 'contacts', label: 'Contacts' },
  { value: 'exports', label: 'Exports' },
  { value: 'issues', label: 'Issues' },
  { value: 'settings', label: 'Settings' },
];

// What each tab keeps in the URL: selected items, and filters with their defaults
const TABS = {
  viewer: {
    selection: ['conversation', 'message'],
    sorts: ['recent', 'oldest', 'alphabetical', 'message_count'],
    filters: {
      sort: 'recent', platforms: [], types: [], search: '', scope: 'names', after: '', before: '',
    },
  },
  media: {
    selection: ['item'],
    sorts: ['newest', 'oldest'],
    filters: { sort: 'newest', platforms: [], types: [], search: '' },
  },
  contacts: {
    selection: ['contact'],
    sorts: ['message_count', 'alphabetical', 'identity_count'],
    filters: { sort: 'identity_count', platforms: [], hasMessages: false, search: '' },
  },
  exports: { selection: ['view', 'run'], sorts: [], filters: {} },
  issues: {
    selection: ['run', 'kind', 'reason', 'item'],
    sorts: [],
    filters: { platforms: [], exports: [], reviewed: false },
  },
  settings: { selection: ['section'], sorts: [], filters: {} },
};

/**
 * Read the state of a tab from URL parameters.
 */
function parseTabState(tab, params) {
  const { selection, sorts, filters: defaults } = TABS[tab];
  const state = { filters: {} };
  for (const key of selection) {
    state[key] = params.get(key);
  }
  for (const [key, defaultValue] of Object.entries(defaults)) {
    const value = params.get(key);
    if (Array.isArray(defaultValue)) {
      state.filters[key] = (value || '').split(',').filter(Boolean);
    } else if (typeof defaultValue === 'boolean') {
      state.filters[key] = value === 'true';
    } else if (key === 'sort') {
      state.filters[key] = sorts.includes(value) ? value : defaultValue;
    } else {
      state.filters[key] = value || defaultValue;
    }
  }
  return state;
}

/**
 * Parse the URL hash, such as #viewer?conversation=123&sort=oldest.
 * @returns {{ tab: string, params: URLSearchParams }}
 */
function parseHash() {
  const [tab, query] = window.location.hash.slice(1).split('?');
  const params = new URLSearchParams(query || '');
  // Links from when runs and imports had pages of their own
  if (tab === 'runs' || (tab === 'settings' && params.get('section') === 'import')) {
    return { tab: 'exports', params };
  }
  return { tab: Object.hasOwn(TABS, tab) ? tab : 'viewer', params };
}

/**
 * Build the URL hash for a tab, leaving out defaults.
 */
function buildHash(tab, state) {
  const { selection, filters: defaults } = TABS[tab];
  const params = new URLSearchParams();
  for (const key of selection) {
    if (state[key]) params.set(key, state[key]);
  }
  for (const [key, defaultValue] of Object.entries(defaults)) {
    const value = String(state.filters[key]);
    if (value !== String(defaultValue)) params.set(key, value);
  }
  const query = params.toString();
  return `#${tab}${query ? `?${query}` : ''}`;
}

/**
 * Get the initial state of all tabs from the URL.
 */
function getInitialRoute() {
  const { tab: active, params } = parseHash();
  const route = { active };
  for (const tab of Object.keys(TABS)) {
    route[tab] = parseTabState(tab, tab === active ? params : new URLSearchParams());
  }
  return route;
}

/**
 * Main application component with tabbed navigation.
 */
function App() {
  const [route, setRoute] = useState(getInitialRoute);
  const routeRef = useRef(route);
  
  // Changes when messages or contacts did, so that all tabs show it
  const [dataVersion, setDataVersion] = useState(0);
  const handleDataChange = useCallback(() => setDataVersion((version) => version + 1), []);
  
  const checkForMessages = useNewMessages(handleDataChange);
  
  const { count: issueCount, refresh: refreshIssues } = useIssueCount();
  const handleRunsChange = useCallback(() => {
    checkForMessages();
    refreshIssues();
  }, [checkForMessages, refreshIssues]);
  const tabs = TAB_OPTIONS.map((option) => (option.value === 'issues'
    ? { ...option, count: issueCount, countLabel: `${issueCount} not reviewed` } : option));

  const activeTab = route.active;
  // Runs can end while another tab is open, or on the command line
  useEffect(() => {
    if (activeTab === 'issues') refreshIssues();
  }, [activeTab, refreshIssues]);

  const changeRoute = useCallback((active, tab, changes) => {
    const next = { ...routeRef.current, active, [tab]: { ...routeRef.current[tab], ...changes } };
    // An item left open would keep reacting to the keyboard
    if (active !== 'media' && next.media.item) {
      next.media = { ...next.media, item: null };
    }
    if (active !== 'issues' && next.issues.item) {
      next.issues = { ...next.issues, item: null };
    }
    routeRef.current = next;
    setRoute(next);
  }, []);

  // Open a tab, or something in it
  const navigate = useCallback((tab, changes = {}, { replace = false } = {}) => {
    changeRoute(tab, tab, changes);
    const hash = buildHash(tab, routeRef.current[tab]);
    if (hash !== window.location.hash) {
      window.history[replace ? 'replaceState' : 'pushState'](null, '', hash);
    }
  }, [changeRoute]);

  // Remember filters. They don't add history entries, as typing would add many.
  const changeFilters = useCallback((tab, filters) => {
    if (routeRef.current.active === tab) {
      navigate(tab, { filters }, { replace: true });
    } else {
      changeRoute(routeRef.current.active, tab, { filters });
    }
  }, [navigate, changeRoute]);

  const handleViewerConversationChange = useCallback(
    (conversation) => navigate('viewer', { conversation, message: null }), [navigate]);
  const handleViewerMessageOpen = useCallback(
    (conversation, message) => navigate('viewer', { conversation, message }), [navigate]);
  const handleViewerFiltersChange = useCallback(
    (filters) => changeFilters('viewer', filters), [changeFilters]);
  const handleMediaItemChange = useCallback(
    (item, options) => navigate('media', { item }, options), [navigate]);
  const handleMediaFiltersChange = useCallback(
    (filters) => changeFilters('media', filters), [changeFilters]);
  const handleContactsContactChange = useCallback(
    (contact) => navigate('contacts', { contact }), [navigate]);
  const handleContactsFiltersChange = useCallback(
    (filters) => changeFilters('contacts', filters), [changeFilters]);
  const handleRunsOpen = useCallback((changes) => navigate('exports', changes), [navigate]);
  const handleIssuesOpen = useCallback(
    (changes, options) => navigate('issues', changes, options), [navigate]);
  const handleIssuesFiltersChange = useCallback(
    (filters) => changeFilters('issues', filters), [changeFilters]);
  const handleSettingsSectionChange = useCallback(
    (section) => navigate('settings', { section }), [navigate]);
  const handleOpenExports = useCallback(
    () => navigate('exports', { run: null, view: null }), [navigate]);

  // Follow links and the browser's back and forward buttons
  useEffect(() => {
    const { tab, params } = parseHash();
    const hash = buildHash(tab, parseTabState(tab, params));
    if (/^#(runs|settings\?section=import)\b/.test(window.location.hash)) {
      window.history.replaceState(null, '', hash);
    }
    const handleHashChange = () => {
      const { tab, params } = parseHash();
      changeRoute(tab, tab, parseTabState(tab, params));
    };
    window.addEventListener('hashchange', handleHashChange);
    return () => window.removeEventListener('hashchange', handleHashChange);
  }, [changeRoute]);

  // All tabs stay mounted, so that they keep their scroll position
  const panels = {
    viewer: (
      <ViewerInterface
        conversationId={route.viewer.conversation}
        messageId={route.viewer.message}
        urlFilters={route.viewer.filters}
        onConversationChange={handleViewerConversationChange}
        onOpenMessage={handleViewerMessageOpen}
        onFiltersChange={handleViewerFiltersChange}
        dataVersion={dataVersion}
        onDataChange={handleDataChange}
        onOpenExports={handleOpenExports}
      />
    ),
    media: (
      <MediaInterface
        mediaId={route.media.item}
        urlFilters={route.media.filters}
        onMediaChange={handleMediaItemChange}
        onFiltersChange={handleMediaFiltersChange}
        dataVersion={dataVersion}
        onOpenExports={handleOpenExports}
      />
    ),
    contacts: (
      <ContactsInterface
        contactId={route.contacts.contact}
        urlFilters={route.contacts.filters}
        onContactChange={handleContactsContactChange}
        onFiltersChange={handleContactsFiltersChange}
        dataVersion={dataVersion}
        onDataChange={handleDataChange}
        onOpenExports={handleOpenExports}
      />
    ),
    exports: (
      <RunsInterface
        visible={activeTab === 'exports'}
        runId={route.exports.run}
        showRuns={route.exports.view === 'runs'}
        onOpen={handleRunsOpen}
        onRunsChange={handleRunsChange}
        dataVersion={dataVersion}
      />
    ),
    issues: (
      <IssuesInterface
        visible={activeTab === 'issues'}
        kind={route.issues.kind}
        reason={route.issues.reason}
        itemId={route.issues.item}
        runId={route.issues.run}
        urlFilters={route.issues.filters}
        onOpen={handleIssuesOpen}
        onFiltersChange={handleIssuesFiltersChange}
        dataVersion={dataVersion}
        onChange={refreshIssues}
      />
    ),
    settings: (
      <SettingsPanel
        section={route.settings.section}
        onSectionChange={handleSettingsSectionChange}
        dataVersion={dataVersion}
        onDataChange={handleDataChange}
      />
    ),
  };

  return (
    <ThemeProvider>
      <SettingsProvider>
        <div className={styles.app}>
          <header className={styles.bar}>
            <h1 className={styles.brand}>Memoria</h1>
            <TabBar options={tabs} value={activeTab} onChange={(tab) => navigate(tab)} label="Main" />
          </header>
          <main className={styles.main}>
            {TAB_OPTIONS.map(({ value }) => (
              <div
                key={value}
                className={`${styles.tab} ${activeTab === value ? '' : styles.hidden}`}
              >
                {panels[value]}
              </div>
            ))}
          </main>
        </div>
      </SettingsProvider>
    </ThemeProvider>
  );
}

export default App;
