/** The outlines of all icons, on a 24 x 24 grid. */
const PATHS = {
  search: <><circle cx="11" cy="11" r="7" /><path d="m20 20-4-4" /></>,
  filter: <path d="M4 7h16M7 12h10M10 17h4" />,
  sort: <path d="M7 5v14m0 0-3-3m3 3 3-3M17 19V5m0 0-3 3m3-3 3 3" />,
  check: <path d="m5 12.5 4.5 4.5L19 7.5" />,
  close: <path d="M6 6l12 12M18 6 6 18" />,
  chevronRight: <path d="m9 5 7 7-7 7" />,
  chevronLeft: <path d="m15 5-7 7 7 7" />,
  chevronDown: <path d="m5 9 7 7 7-7" />,
  chevronUp: <path d="m5 15 7-7 7 7" />,
  more: <path d="M5 12h.01M12 12h.01M19 12h.01" strokeWidth="2.75" />,
  download: <path d="M12 4v11m0 0-4-4m4 4 4-4M5 19.5h14" />,
  refresh: <path d="M20 12a8 8 0 1 1-2.5-5.8M20 4v4.5h-4.5" />,
  edit: <path d="M4 20l1-4L16.5 4.5a2.1 2.1 0 0 1 3 3L8 19l-4 1z" />,
  merge: <path d="M5 4v3a5 5 0 0 0 5 5h9m0 0-3.5-3.5M19 12l-3.5 3.5M5 20v-3a5 5 0 0 1 2-4" />,
  person: <><circle cx="12" cy="8" r="3.75" /><path d="M4.5 20c.6-4 3.6-6 7.5-6s6.9 2 7.5 6" /></>,
  people: <><circle cx="9" cy="8.5" r="3.25" /><path d="M2.75 19c.4-3.5 2.9-5.25 6.25-5.25s5.85 1.75 6.25 5.25M15.5 5.5a3.25 3.25 0 0 1 0 6M17.5 14.2c2.2.6 3.5 2.3 3.75 4.8" /></>,
  message: <path d="M12 4.5c-4.7 0-8.5 3-8.5 6.9 0 2.2 1.2 4.1 3.1 5.4-.1 1.1-.6 2.1-1.4 3 1.7-.2 3.2-.8 4.4-1.7.8.1 1.6.2 2.4.2 4.7 0 8.5-3 8.5-6.9S16.7 4.5 12 4.5z" />,
  image: <><rect x="3.5" y="4.5" width="17" height="15" rx="2.5" /><circle cx="8.5" cy="9.5" r="1.5" /><path d="m4 17 5-4.5 3.5 3 3.5-3 4.5 4" /></>,
  video: <><rect x="3" y="6" width="12.5" height="12" rx="2.5" /><path d="m15.5 11 5.5-3v8l-5.5-3" /></>,
  audio: <path d="M9 18V6l10-2v12M9 18a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0zM19 16a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0z" />,
  file: <path d="M13.5 3.5H7A1.5 1.5 0 0 0 5.5 5v14A1.5 1.5 0 0 0 7 20.5h10a1.5 1.5 0 0 0 1.5-1.5V8.5l-5-5zm0 0v5h5" />,
  link: <path d="M10 14a4 4 0 0 0 5.7 0l3-3A4 4 0 0 0 13 5.3l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1" />,
  alert: <><circle cx="12" cy="12" r="8.5" /><path d="M12 7.75v5M12 16.25h.01" /></>,
  clock: <><circle cx="12" cy="12" r="8.5" /><path d="M12 7.5V12l3 2" /></>,
  play: <path d="M8 5.5v13l10.5-6.5z" fill="currentColor" />,
  pause: <path d="M8.5 6v12M15.5 6v12" strokeWidth="3.5" />,
  split: <path d="M12 20v-6m0 0c0-4-2-6-6.5-8.5M12 14c0-4 2-6 6.5-8.5M5 9.5v-4h4M19 9.5v-4h-4" />,
};

/** An icon next to a label, or in a control that has its own accessible name. */
function Icon({ name, size = 18, className }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.75"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
      style={{ flexShrink: 0 }}
    >
      {PATHS[name]}
    </svg>
  );
}

export default Icon;
