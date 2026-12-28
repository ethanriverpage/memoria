import { Group, Row } from '../ui/Group';
import styles from '../../styles/Runs.module.css';

/** What to know before an upload: which albums get files. */
function UploadTarget({ albums }) {
  return (
    <Group title={albums.length === 1 ? 'Album in Immich' : 'Albums in Immich'}>
      <Row
        label={
          <ul className={styles.albums}>
            {albums.map((album) => <li key={album} dir="auto">{album}</li>)}
          </ul>
        }
      />
    </Group>
  );
}

export default UploadTarget;
