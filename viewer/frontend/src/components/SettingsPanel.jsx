import { useImport } from '../hooks/useImport';
import { useCaptions } from '../hooks/useCaptions';
import CaptionsSection from './settings/CaptionsSection';
import GeneralSection from './settings/GeneralSection';
import ImportSection from './settings/ImportSection';
import MergesSection from './settings/MergesSection';
import StatisticsSection from './settings/StatisticsSection';
import { TabBar } from './ui/Field';
import styles from '../styles/Settings.module.css';

const SECTIONS = [
  { value: 'general', label: 'General' },
  { value: 'import', label: 'Import' },
  { value: 'merges', label: 'Merges' },
  { value: 'captions', label: 'Captions' },
  { value: 'statistics', label: 'Statistics' },
];

/**
 * Settings, imports, and what the archive has.
 *
 * @param {string} section - Section to show, from the URL
 * @param {function} onSectionChange - Callback when another section is opened
 * @param {number} dataVersion - Changes when messages or contacts did
 * @param {function} onDataChange - Callback when messages or contacts changed
 */
function SettingsPanel({ section, onSectionChange, dataVersion, onDataChange }) {
  // Here, so that other tabs show the new messages wherever the user is by then
  const importer = useImport(onDataChange);
  const active = SECTIONS.some(({ value }) => value === section) ? section : SECTIONS[0].value;
  const captions = useCaptions(active === 'captions');

  return (
    <div className={styles.settings}>
      <div className={styles.tabs}>
        <TabBar options={SECTIONS} value={active} onChange={onSectionChange} label="Settings" />
      </div>
      <div className={styles.scroller} data-scroller>
        <div className={styles.column}>
          {active === 'general' && (
            <GeneralSection dataVersion={dataVersion} onDataChange={onDataChange} />
          )}
          {active === 'import' && (
            <ImportSection
              importer={importer}
              dataVersion={dataVersion}
              onDataChange={onDataChange}
            />
          )}
          {active === 'merges' && <MergesSection dataVersion={dataVersion} />}
          {active === 'captions' && <CaptionsSection captions={captions} />}
          {active === 'statistics' && <StatisticsSection dataVersion={dataVersion} />}
        </div>
      </div>
    </div>
  );
}

export default SettingsPanel;
