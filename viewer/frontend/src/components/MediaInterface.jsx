import { useCallback, useEffect, useState } from 'react';
import { API_HOST, getMediaDetail, getMediaGallery, getMediaStats } from '../services/api';
import { usePagedList } from '../hooks/usePagedList';
import { useUrlFilters } from '../hooks/useUrlFilters';
import { formatDateShort } from '../utils/dateFormat';
import { formatPlaybackTime } from '../utils/format';
import { PLATFORM_OPTIONS } from '../utils/platformTheme';
import ContactAutocomplete from './common/ContactAutocomplete';
import MediaModal from './MediaModal';
import FileIcon from './ui/FileIcon';
import Icon from './ui/Icon';
import { ListHeader } from './ui/ListDetail';
import { FilterMenu, SortMenu } from './ui/Menu';
import Notice from './ui/Notice';
import { EmptyState, ErrorState, GridSkeleton, LoadMore } from './ui/StateView';
import styles from '../styles/MediaInterface.module.css';

const TYPE_OPTIONS = [
  { value: 'photo', label: 'Photos' },
  { value: 'video', label: 'Videos' },
];

const SORT_OPTIONS = [
  { value: 'newest', label: 'Newest first' },
  { value: 'oldest', label: 'Oldest first' },
];

// Load more once this close to the end when browsing one by one
const PRELOAD_ITEMS = 5;

/** What a photo or video is, for people who can't see it. */
function describeItem(item) {
  const sender = item.is_from_me ? 'you' : (item.sender || item.contact)?.display_name;
  return [
    item.is_video ? 'Video' : 'Photo',
    sender && `from ${sender},`,
    formatDateShort(item.timestamp),
  ].filter(Boolean).join(' ');
}

/** A photo or video in the grid. */
function MediaTile({ item, onOpen }) {
  const [failed, setFailed] = useState(false);
  const url = item.thumbnail_url || (!item.is_video && item.media_url);
  return (
    <button type="button" className={styles.tile} aria-label={describeItem(item)} onClick={onOpen}>
      {url && !failed ? (
        <img src={`${API_HOST}${url}`} alt="" loading="lazy" onError={() => setFailed(true)} />
      ) : (
        <FileIcon type={item.is_video ? 'video' : 'image'} size={28} />
      )}
      {item.is_video && (
        <span className={styles.duration}>
          <Icon name="play" size={12} />
          {item.duration_ms > 0 && formatPlaybackTime(item.duration_ms / 1000)}
        </span>
      )}
    </button>
  );
}

/**
 * All photos and videos in a grid.
 *
 * @param {string} mediaId - Item that is open, from the URL
 * @param {Object} urlFilters - Filters and sort order from the URL
 * @param {function} onMediaChange - Callback when an item is opened or closed
 * @param {function} onFiltersChange - Callback when filters or sort order change
 * @param {number} dataVersion - Changes when messages or contacts did
 * @param {function} onOpenImport - Goes to the import settings
 */
function MediaInterface({
  mediaId, urlFilters, onMediaChange, onFiltersChange, dataVersion, onOpenImport,
}) {
  const { filters, setFilters, search, setSearch } = useUrlFilters(urlFilters, onFiltersChange);
  // The selected contact is more precise than a text, but not in the URL
  const { sort, platforms, types, search: query, contact = null } = filters;

  const fetchPage = useCallback(({ limit, offset }) => getMediaGallery({
    platform: platforms.join(','),
    type: types.length === 1 ? types[0] : null, // Both means all
    contactId: contact?.id,
    search: contact ? null : query,
    limit,
    offset,
    sort,
  }), [platforms, types, query, sort, contact]);
  const list = usePagedList(fetchPage, dataVersion);
  const { items, loadMore } = list;

  // How many items each platform has
  const [stats, setStats] = useState(null);
  useEffect(() => {
    getMediaStats()
      .then(setStats)
      .catch((err) => console.error('Failed to load media stats:', err));
  }, [dataVersion]);
  const platformOptions = PLATFORM_OPTIONS
    .map((option) => ({ ...option, count: stats ? stats.by_platform[option.value] || 0 : undefined }))
    .filter(({ value, count }) => count !== 0 || platforms.includes(value));

  // The open item comes from the grid, or is loaded if a link opened it
  const selectedIndex = mediaId ? items.findIndex((item) => item.id === mediaId) : -1;
  const [linkedItem, setLinkedItem] = useState(null);
  const [linkError, setLinkError] = useState(null);
  useEffect(() => {
    setLinkError(null);
    if (!mediaId || selectedIndex >= 0) return;
    let current = true;
    getMediaDetail(mediaId)
      .then((detail) => current && setLinkedItem(detail))
      .catch((err) => current && setLinkError(err.message));
    return () => {
      current = false;
    };
  }, [mediaId, selectedIndex]);
  const selectedItem = selectedIndex >= 0
    ? items[selectedIndex]
    : (linkedItem?.id === mediaId && linkedItem) || null;

  // Have the next items ready when browsing near the end
  useEffect(() => {
    if (selectedIndex >= 0 && selectedIndex >= items.length - PRELOAD_ITEMS) loadMore();
  }, [selectedIndex, items.length, loadMore]);

  // Browsing replaces the URL, so that Back closes the item
  const browse = (index) => onMediaChange(items[index].id, { replace: true });

  const renderGrid = () => {
    if (list.loading) return <GridSkeleton className={styles.grid} />;
    if (list.error) {
      return <ErrorState title="Couldn't load media" error={list.error} onRetry={list.refresh} />;
    }
    if (items.length === 0) {
      return query || contact || platforms.length || types.length === 1 ? (
        <EmptyState title="No matches">Try another contact, or clear the filters.</EmptyState>
      ) : (
        <EmptyState
          icon="image"
          title="No media yet"
          action={{ label: 'Import messages', onClick: onOpenImport }}
        >
          Photos and videos from your imported messages show up here.
        </EmptyState>
      );
    }
    return (
      <>
        <ul className={styles.grid} aria-label="Media">
          {items.map((item) => (
            <li key={item.id}><MediaTile item={item} onOpen={() => onMediaChange(item.id)} /></li>
          ))}
        </ul>
        <LoadMore list={list} />
      </>
    );
  };

  return (
    <div className={styles.media}>
      <div className={styles.header}>
        <ListHeader
          title="Media"
          count={list.total}
          actions={
            <>
              <ContactAutocomplete
                className={styles.search}
                label="Search by contact"
                value={search}
                onChange={setSearch}
                selectedContact={contact}
                onSelectContact={(value) => {
                  setFilters({ contact: value, search: '' });
                  setSearch('');
                }}
                hasMedia
              />
              <FilterMenu
                sections={[
                  {
                    title: 'Platform',
                    options: platformOptions,
                    selected: platforms,
                    onChange: (value) => setFilters({ platforms: value }),
                  },
                  {
                    title: 'Type',
                    options: TYPE_OPTIONS,
                    selected: types,
                    onChange: (value) => setFilters({ types: value }),
                  },
                ]}
              />
              <SortMenu
                options={SORT_OPTIONS}
                value={sort}
                onChange={(value) => setFilters({ sort: value })}
              />
            </>
          }
        />
      </div>

      <div className={styles.scroller} data-scroller>
        {linkError && (
          <div className={styles.linkError}>
            <Notice
              tone="error"
              action={{ label: 'Dismiss', onClick: () => onMediaChange(null) }}
            >
              Couldn&apos;t open the linked item. {linkError}
            </Notice>
          </div>
        )}
        {renderGrid()}
      </div>

      {selectedItem && (
        <MediaModal
          item={selectedItem}
          onClose={() => onMediaChange(null)}
          onPrevious={selectedIndex > 0 ? () => browse(selectedIndex - 1) : null}
          onNext={selectedIndex >= 0 && selectedIndex < items.length - 1
            ? () => browse(selectedIndex + 1)
            : null}
        />
      )}
    </div>
  );
}

export default MediaInterface;
