# Interface guide

The interface is a contact sheet and a light table: the media is the content, everything else stays out of its way. This page fixes the look and behaviour so that pages built separately feel like one tool.

## Principles

- **Media first.** Chrome is thin, neutral and low-contrast; nothing is more saturated than the images.
- **Keyboard first.** Every review action has a key, and the key is shown on the control. The mouse always works too.
- **State is in the URL.** Filters, the current asset and the queue position live in the hash, so any view can be bookmarked, reloaded or opened in a second window.
- **No surprises.** No animation longer than 120 ms, no layout shift when a verdict is recorded, no modal dialogs for routine actions.

## Re-import and missing files

Use **Re-import** in the top bar after moving or deleting files. Browse refreshes when the scan finishes. A unique match carries the reviews to the new location. The completion message counts a match as moved when the scan imported its destination, or merged when the destination was already in the ledger.

Open **Missing files** in the review-state filter to inspect a missing asset's last known path, settings and verdict history. Its reviews still count toward statistics. Choose **Remove from ledger** and confirm to delete the entry and its reviews and comparisons.

## Tokens

Defined once as CSS custom properties on `:root` in `web/style.css`; pages never hard-code colours or sizes. Dark is the default for viewing media; light follows `prefers-color-scheme: light`.

| Token | Dark | Light | Use |
|---|---|---|---|
| `--bg` | `#101214` | `#f4f3f0` | Page |
| `--surface` | `#181b1f` | `#ffffff` | Panels, cells |
| `--surface-2` | `#22262b` | `#eceae5` | Inputs, hover |
| `--line` | `#2e333a` | `#d9d6cf` | Hairlines |
| `--text` | `#e7e5e0` | `#1c1d1f` | Body |
| `--muted` | `#9a9fa6` | `#666a70` | Labels, secondary |
| `--accent` | `#f2b233` | `#b87a00` | Focus, selection, the grease-pencil mark |
| `--pass` | `#3fae6b` | `#1f7a45` | Pass |
| `--fail` | `#e0564f` | `#b3322c` | Fail |

Spacing steps: 4, 8, 12, 16, 24, 32 px. Radius: 6 px for panels and inputs, 3 px for cells and chips. Type: `system-ui` at 14 px, 12 px for labels in `--muted` with slight letter spacing; seeds, hashes and paths in `ui-monospace`. Focus is always a 2 px `--accent` outline.

## Shell

A 44 px top bar: the name at the left, then the sections (Browse, Review, Compare, Statistics) as plain text links with an accent underline on the current one, and at the right the counts of stills, clips and long videos with how many are reviewed. Content below uses the full width with 16 px gutters.

## Browse: the contact sheet

Once the ledger contains a track, Browse offers a **Music** kind button. A music tile shows a note, the file name and duration. Open it to play the track and read its lyrics.

- A filter row under the bar: kind as segmented buttons, then subject, attribute, review state and record status as compact selects, a search field, and a cell-size slider (remembered in `localStorage`). Attribute choices show the number of stills carrying each name. Active filters show as removable chips. The count of matching assets is shown at the right.
- The review-state menu offers **All**, **Reviewed**, **Unreviewed**, **Pass**, **Fail** and **Rejected**. **Missing files** appears when files are missing or the current filter includes missing files.
- Browse starts with the newest ledger entries. Choose a date, name, path, duration or size, then use the arrow to reverse the order. Empty values appear last. The URL, saved filters and Review navigation carry the order. Settings can reset the remembered Browse order.
- **Saved filters** opens a searchable list. Use the arrow keys and Enter to apply a match. Sort by name, recent use or manual order. In manual order the move buttons rearrange the bar, too. Rename, switch bar membership or confirm deletion inline.
- **Save filter** and **Save as new** save and apply the active conditions immediately. The generated name appears in a confirmation message. The left panel lists enabled filters in manual order. Search by name, Tab into the list, move with Up and Down, and press Enter to apply. Press Right to focus the entry’s actions and Left to return. Use the actions to rename, remove from the panel or delete. The panel and grid scroll independently. Drag the divider between 160 px and 40% of the window, or double-click to restore 220 px. The browser remembers the desktop width and visibility. Below 900 px the toggle opens an overlay that closes when a filter is applied.
- The grid is dense: cells touch with a 2 px gap, no borders, no captions. Each cell keeps the asset's aspect ratio inside a fixed-height row (justified rows are not required; `object-fit: contain` on `--surface` is fine).
- Marks, drawn like grease pencil on a contact sheet: a pass is a 3 px `--pass` frame; a fail is a `--fail` frame with a diagonal slash across the cell; rejected cells are dimmed with a neutral frame and a circled ×. Unreviewed cells have no mark. The Video source filter can show or hide flagged sources, which carry a corner badge. A small corner glyph distinguishes clips and long videos, with the duration.
- Hover or keyboard focus shows a caption strip with the file name and model. Arrow keys move the focus through the grid; `Enter` opens; `1` and `2` record a verdict on the focused cell without leaving the grid.
- Thumbnails are requested lazily and cells reserve their space before the image arrives.

## Review: the light table

- Two columns. The media takes all remaining width and the full height under the bar, letterboxed on `--bg`. The right panel scrolls independently and starts at half the window width. Drag the divider to resize it, or focus the divider and use the arrow keys in 16 px steps. Home sets the minimum panel width of 320 px. End sets the maximum, leaving 30% of the window for media. The browser remembers the width across review pages. Double-click to reset. Below 900 px the panel drops below the media and the divider disappears.
- Right panel, top to bottom: position in the queue ("12 / 340") with previous and next; the verdict controls; the settings; the prompt.
- The Pass, Fail and Reject controls show the latest outcome as a filled button with a check icon and `aria-pressed="true"`; the other controls remain outlined and unpressed. Pass and Fail use their outcome colours, while Reject uses a neutral fill. Pressing the selected outcome again records a new verdict. The controls refresh with the asset after save or undo.
- Selected Pass/Fail text contrast is 6.68:1 / 5.02:1 in dark mode and 5.35:1 / 6.16:1 in light mode. Neutral Reject text contrast is 7.05:1 in dark mode and 4.90:1 in light mode. The focus outline remains visible over the fill.
- Directly below the verdict buttons, the GOOD, BAD and new-category inputs share a row that wraps on narrow panels. Each search filters its own group. The marks below scroll independently at 60% of the viewport height.
- In review and in each mark editor column, a narrow category label sits beside wrapping chips. Hover a shortened label to read its full name. Empty categories share a wrapping line of dashed drop targets at the end of each group. A new category briefly flashes in both groups. Dropping a chip onto a pill expands it into a category row. Categories and labels follow the page locale, with uncategorised marks last. Selected chips use the polarity colour. Existing verdicts open with their marks selected.
- Press `c` to focus the category input. Enter adds a category to both groups. Drag a chip onto a category or the uncategorised section in its own group to move it. A manual placement survives changes to keyword rules.
- The Attributes section lets a reviewer add or remove attributes on a still; Enter or comma adds names, including pasted comma-separated lists. Suggestions use attributes already in use. Videos show inherited attributes and link to the source still, or explain when no source still is in the ledger. `F2` focuses the input. Attribute changes save immediately and report failures in the section.
- The mark editor opens on the current asset’s domain. Select **Stills and videos** or **Music** to edit that vocabulary.
- In the mark editor, expand a category label to see its source or management controls. Its category selector offers each category, uncategorised, and automatic assignment by keyword. In **Edit marks and categories**, deleting a mark detaches it from every verdict that carries it. Deactivating it preserves those links. Deleting a category moves its marks to manual uncategorised placement and disables its configuration rule until the category is created again. Both delete controls show the affected count and require a second activation within six seconds. Cancel, Escape or leaving the control dismisses the confirmation.
- Focus GOOD with `g` or BAD with `b`. Enter selects the first match or creates a mark, then clears the input. Escape leaves the input. Click a chip or press its shortcut to toggle it. Pass (`1`) and Fail (`2`) save the selected marks and note. Reject (`3`) opens two choices for a video with a source. Choose **Unfit as a video source** (`1`) to reject the video and flag its source, or **Reject the video and its source image** (`2`) to also reject the still. Escape, another `3`, or an outside click cancels. Browse offers the same choices on the focused video. The floating Undo button stays available for eight seconds across Review and Browse. Hover or focus pauses the countdown. Clicking it or pressing `u` restores the marks and note for editing. Undoing a combined rejection restores the prior source verdict if the linked rejection is still current. A later source verdict is kept. Rejected videos flag their source. A still’s related assets section lists those videos and lets the reviewer set a manual flag. Arrow keys navigate without judging.
- The information panel uses four columns from 640 px, three from 540 px, two from 420 px and one below. Source links and sibling videos lead the first column. Text wraps inside each column. Below 180 px, definition labels sit above their values.
- Settings as a two-column definition list: model, steps, cfg, sampler, scheduler, seed, size, LoRAs. Each value is a link that filters Browse by that value.
- Prompt and negative prompt as tag chips that wrap; a toggle switches to the raw text. Every prompt and the lyrics have a Copy button for the stored text. The original record has a Copy button for the displayed JSON. Tags are links to Browse filtered by that tag.
- Below: a linked source thumbnail initially 264 px high, scaled to fit its column, with a corner handle to resize it and double-click to reset and small thumbnails for derived assets, the verdict history, and a collapsed raw record.
- The next asset in the queue is preloaded.

## Prompt translations

Switch on **Show translation** in a prompt or segment heading to display each translation below its original. Differences has a separate checkbox. Waiting units show an ellipsis. Failed units offer Retry. Focus a unit and press E to edit its translation or retry a failure. Shift+E restores machine translation for an edited unit. The icons beside each translation offer the same actions. Enter saves, Shift+Enter inserts a line break and Escape cancels. Edited translations offer **Use machine translation**. Copy controls use the original text.

## Long video

The review layout with a timeline under the player: one block per segment, width proportional to duration, labelled with its first facet values; the block under the playhead is outlined in `--accent`. Clicking a block seeks. The right panel shows the shared prompt once, then a full-width list below the information columns, limited to 40% of the viewport height, showing segments with their time ranges, facets, seeds, clip links and prompts. The playing segment has an accent bar and a highlighted heading. With Follow playback enabled, the list scrolls to each new segment. Scrolling manually pauses following until the next segment. Go to current segment jumps there even with following disabled. The Differences panel opens at the top, marks the first segment in place, then follows segment changes the same way and has a Copy button on each side of each prompt row. Marks are attached to the segment under the playhead, shown as a tick in their polarity colour on that block. `Space` plays and pauses, `,` and `.` step to the previous and next segment.

Videos open paused alongside the one generated just before this one. Among earlier videos of the same kind and source, a rejected video is chosen only when all earlier ones are rejected. The sibling list shows newest first with local dates and times. Generation time comes from the run-time record or, when unavailable, the media modification time. Asset ID breaks ties. The checkbox above the players remembers this preference. Closing a pair keeps that asset in single view. Press the active Compare button to close the pair. The Differences panel aligns the video under review and the compared video in two columns, with sticky side labels and full prompt tags aligned by their common sequence. Show unchanged fields is remembered in this browser; the count and copied text include only changed fields and tags. In tight spaces, open Differences as an overlay.

Choose **Compare** beside a video from the same source to watch it alongside the video under review. Each sibling and each player shows its latest outcome and BAD marks, with segment numbers where available. Expand +N for more than six marks. The Include GOOD setting is remembered in this browser. By default, the video under review determines the arrangement. Portrait videos sit side by side and other videos stack. In Settings, choose automatic fitting for a portrait display or fix either arrangement. Drag the differences panel separator or use its arrow keys to resize it. Double-click to restore its default. Both players share playback controls. The timeline, marks and review keys still apply to the left video. Record a preference in the strip, open the full settings comparison, or press Escape to return to one player.

## Music

A track opens paused. Below the filename, click or drag the waveform, or use the seek slider. The waveform uses `--muted` ahead of the `--accent` playhead and `--text` behind it. A flat rail supports seeking while peaks are unavailable. Files larger than 150 MiB or longer than 30 minutes use this rail throughout playback to limit decoding memory. The transport shows the current time and length. Pinned marks follow, then scrolling lyrics with dimmed section headings and a copy button.

| Music review key | Action |
|---|---|
| Space | Play or pause |
| `,` / `.` | Seek back or forward five seconds |
| `/` | Toggle looping |
| `[` / `]` | Change playback speed (0.5×, 1×, 1.5×, 2×) |
| Shift + a mark's letter or Shift + click | Pin the mark at the playhead |

A plain mark applies to the whole track. Pinning replaces that selection with a position rounded to a tenth of a second. Pin again elsewhere to add a position. Click a tick (GOOD in `--pass`, BAD in `--fail`) or its listed time to seek. Removing the last pin keeps the whole-track mark. Toggling a selected mark removes all its pins. Saving and undoing preserve positions.

Other takes lists tracks generated with the same settings and a different seed, newest first, with their verdicts and generation times. In Browse, press Space on a focused track to listen from the start. Press Space again or leave the cell to stop.

## Compare

Two equally sized players with one shared transport (play, pause, seek, speed) and one shared timeline; settings shown as a diff table with only the differing rows expanded. `1` chooses the first video (top or left), `2` the second (bottom or right), and `0` records a draw.

## Statistics

Plain tables with sticky headers, sortable by any column. Rates are shown as a number with a thin horizontal bar; rows under the minimum sample size are dimmed and labelled undecided. Clicking a row opens Browse filtered to the assets behind it.

## Text

Every string comes from the locale files. Labels are short nouns; buttons are verbs. Numbers use the browser's locale formatting.

## Settings

Open Settings after Statistics to change comparison, layout and browse preferences. The Prompts group controls whether prompt lists follow playback. Changes apply immediately to open tabs in this browser. Each modified preference has its own reset button.

## Removed prompt parts

In Review or the Differences panel, select × beside a sentence or tag. Choose **This subject only** or **All subjects** to record where the removal applies. Music and visual prompts have separate removals, as do positive and negative prompts. Existing generation records keep their original text.

With the keyboard, Tab to a prompt, use the arrows to select a unit and press Delete. Press the numbered key for a scope or Escape to cancel. Removed units appear dimmed and struck through with their scope. Select Restore or press Delete again to restore the unit. Copy keeps the original prompt. **Copy without removed parts** copies the filtered text.

Open **Settings → Removed prompt parts** to search the text, filter by subject, edit a note or restore an entry. The Settings link shows the current count.
