---
name: Memoria
description: A quiet, Apple-like web interface for processing personal data exports and browsing the messages in them.
colors:
  bg: "oklch(0.99 0.002 264)"
  bg-sidebar: "oklch(0.967 0.003 264)"
  bg-raised: "oklch(0.995 0.001 264)"
  fill: "oklch(0.55 0.01 264 / 0.1)"
  fill-strong: "oklch(0.55 0.01 264 / 0.18)"
  separator: "oklch(0.55 0.01 264 / 0.2)"
  control: "oklch(0.995 0.001 264)"
  text: "oklch(0.24 0.008 264)"
  text-secondary: "oklch(0.49 0.01 264)"
  accent: "oklch(0.555 0.19 255)"
  accent-hover: "oklch(0.51 0.185 256)"
  accent-text: "oklch(0.51 0.185 256)"
  accent-tint: "oklch(0.555 0.19 255 / 0.12)"
  on-accent: "oklch(0.995 0.002 255)"
  danger: "oklch(0.54 0.2 27)"
  danger-hover: "oklch(0.49 0.19 27)"
  danger-text: "oklch(0.5 0.19 27)"
  danger-tint: "oklch(0.54 0.2 27 / 0.1)"
  success-text: "oklch(0.49 0.13 150)"
  bubble: "oklch(0.925 0.004 264)"
  match: "oklch(0.89 0.14 95)"
  match-current: "oklch(0.8 0.16 75)"
  on-match: "oklch(0.24 0.02 80)"
  scrim: "oklch(0.2 0.01 264 / 0.4)"
  stage: "oklch(0.16 0.004 264)"
  stage-fill: "oklch(0.32 0.004 264 / 0.8)"
  stage-fill-hover: "oklch(0.42 0.004 264 / 0.9)"
  on-stage: "oklch(0.97 0.002 264)"
  bg-dark: "oklch(0.19 0.004 264)"
  bg-sidebar-dark: "oklch(0.225 0.005 264)"
  bg-raised-dark: "oklch(0.265 0.006 264)"
  fill-dark: "oklch(0.8 0.01 264 / 0.11)"
  fill-strong-dark: "oklch(0.8 0.01 264 / 0.2)"
  separator-dark: "oklch(0.8 0.01 264 / 0.15)"
  control-dark: "oklch(0.42 0.008 264)"
  text-dark: "oklch(0.96 0.003 264)"
  text-secondary-dark: "oklch(0.73 0.008 264)"
  accent-text-dark: "oklch(0.74 0.13 250)"
  accent-tint-dark: "oklch(0.62 0.18 253 / 0.24)"
  danger-hover-dark: "oklch(0.59 0.2 27)"
  danger-text-dark: "oklch(0.74 0.15 25)"
  danger-tint-dark: "oklch(0.65 0.2 27 / 0.17)"
  success-text-dark: "oklch(0.78 0.15 150)"
  bubble-dark: "oklch(0.305 0.006 264)"
  scrim-dark: "oklch(0.1 0.005 264 / 0.6)"
typography:
  headline:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', sans-serif"
    fontSize: "1.375rem"
    fontWeight: 600
    lineHeight: 1.2
  title:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', sans-serif"
    fontSize: "1.0625rem"
    fontWeight: 600
    lineHeight: 1.4
  body:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', sans-serif"
    fontSize: "0.9375rem"
    fontWeight: 400
    lineHeight: 1.4
  label:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', sans-serif"
    fontSize: "0.8125rem"
    fontWeight: 500
    lineHeight: 1.4
  caption:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', sans-serif"
    fontSize: "0.6875rem"
    fontWeight: 400
    lineHeight: 1.4
rounded:
  sm: "6px"
  base: "10px"
  lg: "14px"
  bubble: "18px"
components:
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.on-accent}"
    typography: "{typography.label}"
    rounded: "{rounded.base}"
    padding: "6px 14px"
    height: "34px"
  button-primary-hover:
    backgroundColor: "{colors.accent-hover}"
  button-secondary:
    backgroundColor: "{colors.fill}"
    textColor: "{colors.text}"
    typography: "{typography.label}"
    rounded: "{rounded.base}"
    padding: "6px 14px"
    height: "34px"
  button-secondary-hover:
    backgroundColor: "{colors.fill-strong}"
  button-plain:
    textColor: "{colors.accent-text}"
    typography: "{typography.label}"
    rounded: "{rounded.base}"
    padding: "6px 8px"
    height: "34px"
  button-plain-hover:
    backgroundColor: "{colors.accent-tint}"
  button-danger:
    backgroundColor: "{colors.danger}"
    textColor: "{colors.on-accent}"
    typography: "{typography.label}"
    rounded: "{rounded.base}"
    padding: "6px 14px"
    height: "34px"
  button-danger-hover:
    backgroundColor: "{colors.danger-hover}"
  button-danger-plain:
    backgroundColor: "{colors.danger-tint}"
    textColor: "{colors.danger-text}"
    typography: "{typography.label}"
    rounded: "{rounded.base}"
    padding: "6px 14px"
    height: "34px"
  icon-button:
    textColor: "{colors.text-secondary}"
    rounded: "8px"
    size: "32px"
  icon-button-hover:
    backgroundColor: "{colors.fill}"
    textColor: "{colors.text}"
  text-field:
    backgroundColor: "{colors.fill}"
    textColor: "{colors.text}"
    rounded: "{rounded.base}"
    padding: "6px 11px"
    height: "34px"
  segment:
    textColor: "{colors.text-secondary}"
    typography: "{typography.label}"
    rounded: "8px"
    padding: "3px 14px"
    height: "28px"
  segment-selected:
    backgroundColor: "{colors.control}"
    textColor: "{colors.text}"
  group:
    backgroundColor: "{colors.fill}"
    rounded: "{rounded.base}"
  group-row:
    textColor: "{colors.text}"
    typography: "{typography.body}"
    padding: "8px 14px"
    height: "44px"
  list-row:
    textColor: "{colors.text}"
    rounded: "{rounded.base}"
    padding: "8px 10px"
    height: "64px"
  list-row-selected:
    backgroundColor: "{colors.accent-tint}"
  menu:
    backgroundColor: "{colors.bg-raised}"
    rounded: "{rounded.base}"
    padding: "5px"
  menu-item:
    textColor: "{colors.text}"
    rounded: "{rounded.sm}"
    padding: "4px 8px"
    height: "32px"
  dialog:
    backgroundColor: "{colors.bg-raised}"
    textColor: "{colors.text}"
    rounded: "{rounded.lg}"
    width: "440px"
  notice-error:
    backgroundColor: "{colors.danger-tint}"
    textColor: "{colors.danger-text}"
    rounded: "{rounded.base}"
    padding: "8px 12px"
  bubble-received:
    backgroundColor: "{colors.bubble}"
    textColor: "{colors.text}"
    typography: "{typography.body}"
    rounded: "{rounded.bubble}"
    padding: "8px 13px"
  bubble-sent:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.on-accent}"
    typography: "{typography.body}"
    rounded: "{rounded.bubble}"
    padding: "8px 13px"
---

# Design System: Memoria

This covers the web interface in `viewer/frontend`. Tokens live in `src/styles/global.css` and shared parts in `src/components/ui/`. If this file and the code disagree, find out which one is wrong and fix it in the same change.

## Overview

**Creative North Star: "The Quiet Archive"**

Memoria holds years of someone's conversations and photos. The interface is the shelf, not the exhibit: cool near-white or near-black surfaces, one blue, the system font, and controls that behave the way the operating system taught people to expect. It is loosely Apple HIG in its grouped rows, segmented controls, list and detail panes and native dialogs, without imitating any one Apple app.

It should be simple and self-explanatory. A label, an icon and a count do the work that a paragraph would do elsewhere, and longer explanations belong in `docs/`. When a page needs a paragraph to be understood, the page is wrong.

It is also honest. Runs process and upload files that matter to people, so a partial result never looks like a success, and "couldn't check" never looks like "missing". The earlier interface had gradient avatars, big-number stat cards, colored side stripes and blue pills. Those were removed on purpose and do not come back.

**Key Characteristics:**
- Cool, barely tinted neutrals and a single blue accent
- One system font in five sizes; hierarchy comes from weight and secondary text
- Translucent fills group content; shadows only lift what floats
- Very little text, in sentence case, with each fact said once
- Light and dark are equals; only the media viewer is always dark
- Short state changes, no decorative motion

## Colors

Neutrals with a trace of cool blue (hue 264), one saturated blue, and semantic colors that appear only when they mean something. Names match the CSS custom properties: `bg` is `--bg`. A `-dark` suffix is the value of the same property under `[data-theme="dark"]`. A token without one is the same in both themes.

### Primary
- **Archive Blue** (`accent`, `oklch(0.555 0.19 255)`): the background of the primary button, sent messages, progress bars and filter count badges. Only `on-accent` goes on top of it.
- **Link Blue** (`accent-text`): the accent as text, for plain buttons, links, check marks and focus rings. It is darker in light mode and lighter in dark mode, so that it stays readable.
- **Selection Wash** (`accent-tint`): the selected list row, a chosen contact, the highlighted message and hover on plain buttons.

### Neutral
- **Page** (`bg`): content: conversations, details, settings.
- **Shelf** (`bg-sidebar`): the top bar and the list pane.
- **Raised** (`bg-raised`): menus, dialogs and reactions, which are above the page.
- **Fill** (`fill`) and **Strong Fill** (`fill-strong`): translucent, so they work on any surface. Fill is for groups, fields, secondary buttons and hover. Strong Fill is for hover on something that is already filled, avatars and progress tracks.
- **Hairline** (`separator`): 1px lines between rows and panes.
- **Thumb** (`control`): the selected segment of a segmented control.
- **Ink** (`text`) and **Quiet Ink** (`text-secondary`): the thing itself, and everything about it (times, counts, details, idle icons).
- **Received Bubble** (`bubble`): messages from others, audio and files.
- **Stage** (`stage`, `stage-fill`, `on-stage`): the media viewer and video backgrounds, dark in both themes.

### Semantic
- **Danger** (`danger`, `danger-text`, `danger-tint`): destructive actions, errors, and files that are missing.
- **Success** (`success-text`): only the check icon of something that fully succeeded.
- **Search Marker** (`match`, `match-current`): found text, and the match you are at, with `on-match` on top.

### Named Rules
**The One Accent Rule.** Blue means "act here", "this is selected" or "you sent this". It is never decoration. Platform icons keep their own brand colors and are the only other hues in the normal interface.

**The Token Rule.** Components use the names in `global.css` only. If a color is missing, add a token for both themes. The one exception is the mid-grey behind Snapchat overlays, which has to show both white and black artwork.

**The Two Signals Rule.** Color is never the only signal. A status always has an icon and words too.

**The AA Rule.** Text meets WCAG AA (4.5:1) on every surface it is used on, tints included, in both themes. The tightest pairs are Link Blue on a selected sidebar row (about 4.5:1) and white on Archive Blue (about 4.75:1), so don't lighten either.

## Typography

**Font:** the system font (`-apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', sans-serif`) for everything.

It looks native on each device and loads nothing. There is no display font and no monospace.

### Hierarchy
- **Headline** (600, 1.375rem, 1.2; `--text-xl`): the title of a detail page, such as a contact's name or the outcome of a run. One per page.
- **Title** (600, 1.0625rem; `--text-lg`): list headers and dialog titles.
- **Body** (400, 0.9375rem, 1.4; `--text-base`): messages and row labels. Names in lists use the same size at 600.
- **Label** (400 to 600, 0.8125rem; `--text-sm`): the most used size: buttons and segments at 500, group titles at 600, details and times at 400.
- **Caption** (400 or 600, 0.6875rem; `--text-xs`): message times, durations and menu section titles.

### Named Rules
**The Weight First Rule.** Set things apart with weight 600 and Quiet Ink before reaching for a larger size. Do not add a size.

**The Steady Numbers Rule.** Counts, times and progress use `tabular-nums`, so they don't jitter, and `toLocaleString()`, so 24,261 reads as a number.

**The Long Name Rule.** Names, paths and captions can be any length. List rows cut them off with an ellipsis; details and dialogs wrap them with `overflow-wrap: anywhere`. Running text stays within 36 to 65 characters.

## Layout

The window never scrolls; panes do. A 52px top bar holds the name and the six tabs: Messages, Media, Contacts, Exports, Issues and Settings. Issues has the number of files that are left to look at. All tabs stay mounted and keep their scroll position, and selection and filters are in the URL.

There are three page shapes:
- **List and detail:** a 340px list next to the selected item, for Messages, Contacts, Issues and the list of runs in Exports. Messages are centered in at most 860px.
- **Single column:** at most 640px wide and centered, with 24px padding, for Exports, runs, contact details and Settings.
- **Grid:** square tiles of at least 150px with 4px gaps, for Media and the files of an issue.

Spacing has no tokens. It mostly uses 4, 8, 12, 16 and 24px: 8px between related things, 10 to 12px between an avatar or icon and its text, 16px between blocks and 24px between groups.

**Breakpoints:**
- **900px:** the media viewer becomes one scrolling column with the media on top.
- **768px:** the detail replaces the list, with a Back button; the app name goes; columns use 16px padding; media tiles shrink to 100px with 2px gaps.
- **480px:** segments get tighter, and the tabs use the smallest text so that all six fit on a phone.
- **`pointer: coarse`:** buttons, icon buttons and fields grow to 40px and menu items to 42px. Fields use 1rem text, so that iOS doesn't zoom in.
- **`hover: none`:** what appears on hover is always visible, but fainter.

**The 375 Rule.** Every page works at 375px without scrolling sideways.

## Elevation & Depth

The page is flat. Depth comes from tone: Shelf behind, Page in front, and translucent fills to group things. Shadows are only for what is really above the page.

### Shadow Vocabulary
- **Control** (`--shadow-control`: `0 1px 2px oklch(0.2 0.01 264 / 0.14)`): the selected segment.
- **Raised** (`--shadow-raised`: `0 0 0 1px oklch(0.3 0.01 264 / 0.08), 0 8px 28px oklch(0.2 0.01 264 / 0.16)`): menus, suggestions and dialogs. Its 1px ring draws the edge, which matters most in dark mode.

Both have dark values. A Scrim (`scrim`) dims the page behind a dialog.

**The Floating Only Rule.** Cards, rows, tiles and bubbles have no shadow. Apart from the selected segment, only what covers the page does.

## Shapes

Gently rounded, and rounder as things get more personal:
- **6px** (`--radius-sm`): menu items, media tiles and overlay choices.
- **8px** (literal): what sits inside or next to a 10px control: segments, icon buttons, platform tabs.
- **10px** (`--radius`): the default, for buttons, fields, groups, list rows, menus and notices.
- **14px** (`--radius-lg`): dialogs.
- **18px** (`--radius-bubble`): messages and their attachments.
- **Circles:** avatars, spinners and the play button.

Borders are 1px Hairlines that separate things. They don't outline boxes; the exception is an inset hairline around content that is missing or empty. Icons are 24-grid outlines with a 1.75 stroke and round ends, drawn in the current color.

## Components

Start with the parts in `src/components/ui/`. A new page is usually an arrangement of these, not new CSS. Shared states:
- **Focus:** a 2px Link Blue outline, 2px away. Inside scrolling panes it is drawn inwards.
- **Active:** buttons shrink to 97%.
- **Disabled:** 45% opacity.
- **Busy:** a spinner in the button, which can't be clicked.

### Buttons
Compact and calm (34px high, 10px radius, 0.8125rem at 500).
- **Primary:** Archive Blue, for the next step. A button stops being primary when it is no longer the next step: "Preview again" is secondary once there is a preview.
- **Secondary:** Fill, the default.
- **Plain:** Link Blue text without a background, for small actions such as "Try again" and "Show all 12".
- **Danger Plain:** Danger text on its tint. It opens a confirmation, such as "Delete" in a row.
- **Danger:** solid red, only in the confirmation that does the destructive thing.
- **Icon button:** 32px, Quiet Ink, with a Fill on hover and while its menu is open. It always has an accessible name.

### Segmented Controls and Tabs
A Fill track with 2px padding; the selected segment is a raised Thumb. The same look is used for the main tabs, the sections of Settings and choices with a few short options. They are navigation buttons or radio buttons underneath.

### Fields
Filled, not outlined. On focus they get a Link Blue border and a soft Accent Tint ring. Search has an icon, its label as the placeholder, and a clear button.

### Groups and Rows
The main building block, like iOS Settings. A small title in Quiet Ink sits above a filled, rounded block of rows (44px or higher) with hairlines between them. A row has an optional icon or checkbox, a label, an optional second line, and a value on the right. A clickable row is one button with a chevron. An expanding row shows its content below it.

### Lists
Rows of 64px with a 42px avatar and two lines: the name and time, then the subtitle and platform icons. Hover is a Fill, and the selected row is a Selection Wash. The header has the title, a count, and icon buttons for sorting and filtering, with one search field below.

### Menus
Open below an icon button and grow from its corner in 140ms. Filters stay open while choosing, show a count badge on the button and offer "Clear filters". The arrow keys, Home, End, Escape and Tab all work, and focus returns to the button.

### Dialogs
The browser's own `<dialog>`: 440px wide, or 400px for confirmations, with buttons at the bottom right. The title of a confirmation is the question, such as "Cancel this run?". The buttons name the action, such as "Cancel run", never "OK" or "Yes". If the subject changes while the dialog is open, keep it open and say so, with one Close button.

### Notices and States
- **Notice:** one line with an icon, next to what it is about. Errors use Danger; other tones use Fill.
- **Empty:** an icon, a title and usually one button. Add a line of text only when people have to do something elsewhere.
- **Error:** "Couldn't load conversations", the reason, and "Try again".
- **Loading:** pulsing placeholders shaped like the content, after 150ms, so that quick loads don't flash.

### Progress and Status
A Progress Card says what is happening now, with a 6px bar only if the total is known, and counts and times below it. A status is an icon and a few words: "Uploaded" with a green check, "Uploaded, 5 left out" with an alert, "Uploaded, 3 missing" with a red alert. The headline of a run is its outcome in a few words.

### Messages
The signature component. Received messages are grey on the left and sent ones are blue on the right, at most 72% or 560px wide. Messages in a row from one person are 3px apart, others 12px. A linked or found message gets a Selection Wash behind it. Audio, files and shared posts use the same radius, so they read as part of the conversation.

### Media Viewer
The full window, on the dark Stage in both themes, with controls in translucent dark fills. Details and the messages around the item are in a 360px pane in the normal theme.

### Motion
- **140ms** (`--fast`) for hover, press and menus; **220ms** (`--medium`) for dialogs, panes and content that appears.
- Everything eases out with `cubic-bezier(0.22, 1, 0.36, 1)`. Only opacity, transforms and colors change. Progress bars are slower, at 600ms, so that they glide between updates.
- On a phone, the detail slides in by 24px, so that it's clear where Back goes.
- With `prefers-reduced-motion`, animations take 1ms, and videos don't start by themselves.

### Words
- Sentence case, short and plain: "Look for exports again", "3 of 76 files are missing in Immich".
- Say what happened, then what to do: "Immich refused the connection. Check its address and key."
- A raw error is never the main message.
- One name per thing. Buttons, titles and statuses use the same words for the same action.

## Do's and Don'ts

### Do:
- **Do** build with `Group`, `Row`, `Button`, `Dialog`, `Notice`, `StateView`, `ListDetail` and `ProgressCard` before writing new CSS.
- **Do** say each fact once. If the icon, title or button already says it, leave the sentence out.
- **Do** give a view one main action, and let everything else be secondary or plain.
- **Do** group long results into counted rows that expand for an example, such as "Jordan Blake · 44 captions", instead of listing everything.
- **Do** keep a short, clear warning before something is deleted, replaced or left partial. This is the text that stays.
- **Do** lead with the real outcome, including what was left out, failed or could not be checked.
- **Do** design the loading, empty, error, disabled and very long name states, not only the ideal one.
- **Do** put focus somewhere sensible after a dialog closes or a run ends, and announce progress without repeating it constantly.
- **Do** check changes at 375px and on desktop, in light and dark, by keyboard and with reduced motion, using the sample data in `fixtures/`, never real exports.

### Don't:
- **Don't** write explanatory paragraphs on a page. Put details in `docs/`.
- **Don't** repeat a heading in the row below it, or the same label on every row.
- **Don't** use gradients, big-number stat cards, colored side stripes, colored pills or decorative icons.
- **Don't** add a second accent, a web font, or a color that isn't a token.
- **Don't** put shadows on cards, or cards inside cards.
- **Don't** show a green check if anything was left out, set aside or missing.
- **Don't** use `alert()`, browser-default disclosure triangles or silent failures.
- **Don't** stack fields and switches above a list. Keep one search field there and put the rest in the filter menu.
- **Don't** animate to entertain, or let content jump while it loads.
