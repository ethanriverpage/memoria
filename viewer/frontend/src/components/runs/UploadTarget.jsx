import { Group, Row } from '../ui/Group';
import Notice from '../ui/Notice';
import styles from '../../styles/Runs.module.css';

/** What to know before an upload: which albums get files, and that some may be double. */
function UploadTarget({ albums, footer }) {
  return (
    <>
      <Notice tone="warning">
        Photos that were already uploaded from another backup may appear twice.
      </Notice>
      <Group
        title={albums.length === 1 ? 'Files go to this album' : 'Files go to these albums'}
        footer={footer}
      >
        <Row
          label={
            <ul className={styles.albums}>
              {albums.map((album) => <li key={album} dir="auto">{album}</li>)}
            </ul>
          }
        />
      </Group>
    </>
  );
}

export default UploadTarget;
