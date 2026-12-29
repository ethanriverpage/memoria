import { useCallback, useState } from 'react';
import { usePagedList } from '../../hooks/usePagedList';
import { plural } from '../../utils/format';
import { groupFiles } from '../../utils/runs';
import Dialog from '../ui/Dialog';
import { Group, Row } from '../ui/Group';
import { ErrorState, ListSkeleton, LoadMore } from '../ui/StateView';

/**
 * The names of the files behind a number, by folder.
 *
 * @param {string} title - What is the matter with them
 * @param {function} fetchFiles - Gets a page of them for {limit, offset}: {total, files,
 *   unnamed}. Must be stable.
 */
function FilesDialog({ title, fetchFiles, onClose }) {
  const [unnamed, setUnnamed] = useState(0);
  const fetchPage = useCallback(async ({ limit, offset }) => {
    const data = await fetchFiles({ limit, offset });
    setUnnamed(data.unnamed || 0);
    // Several files can have the same name
    return { total: data.total, items: data.files.map((path, i) => ({ id: offset + i, path })) };
  }, [fetchFiles]);
  const list = usePagedList(fetchPage);

  let content;
  if (list.error) {
    content = <ErrorState title="Couldn't load the files" error={list.error} onRetry={list.refresh} />;
  } else if (list.loading) {
    content = <ListSkeleton rows={3} />;
  } else {
    content = (
      <>
        {groupFiles(list.items.map(({ path }) => path)).map(({ folder, files }) => (
          <Group key={folder} title={folder && <span dir="auto">{folder}</span>}>
            {files.map(({ name, count }) => (
              <Row
                key={name}
                label={<span dir="auto">{name}</span>}
                value={count > 1 ? count.toLocaleString() : undefined}
              />
            ))}
          </Group>
        ))}
        <LoadMore list={list} />
        {!list.hasMore && (unnamed > 0 || !list.total) && (
          <Group>
            <Row label={unnamed ? `${plural(unnamed, 'file')} without a known name` : 'No longer known'} />
          </Group>
        )}
      </>
    );
  }
  return <Dialog title={title} onClose={onClose} width={560}>{content}</Dialog>;
}

export default FilesDialog;
