# Periodic table screen and print improvements

Updated: 4 October 2026

Page: [`periodic-table-experiment.html`](../periodic-table-experiment.html)

## Current local version

On 4 October 2026, the owner requested preserving the improved version as a
backup, restoring the original page, and changing only its page background.

- Backup: [`periodic-table-experiment.improved-2026-10-04.html.bak`](../backups/periodic-table-experiment.improved-2026-10-04.html.bak).
- The working page was restored from `HEAD:periodic-table-experiment.html`.
- Its sole change is the body's `background` declaration: the original dark
  radial gradient is replaced with the light color `#f1f5f9`.
- Original text colors, panels, tile colors, layout, controls, translations,
  HTML, and JavaScript are retained exactly.
- Byte comparison confirms that undoing this background substitution produces
  the original file exactly. The backup matches the previous improved file
  byte for byte. `git diff --check` passes.
- The current local page has SHA-256
  `516b28eed1e94beebc60012e4c4a304ade961fca03354206d2936668035c7aa9`.

This background-only edit has not been deployed. The Pi remains on the original
version restored during the server revert below. The remaining improvement
descriptions and print checks in this document describe the archived backup,
not the current working page.

## Earlier improvement purpose (historical)

Make the interactive table easier to read with a slightly lighter background,
and provide an ink-saving print layout for all 118 elements. Keep the page
self-contained and support both English and Telugu.

## Backup improvements (historical)

| Area | Implementation |
| --- | --- |
| Screen appearance | Softer blue-gray background, lighter panels, brighter secondary text, and pastel element tiles. |
| Print appearance | White page and panels, dark text, pale category fills, thin tile borders, and a solid title that remains visible without printed backgrounds. |
| Page layout | A4 landscape with 8 mm margins; all 18 groups, seven periods, and two detached series fit together. Print columns shrink to the paper width instead of retaining screen minimum widths. |
| Printed content | Hide navigation, language and print buttons, interaction instructions, and element dialogs. Use a concise print subtitle and retain the table, legends, and educational note. |
| Tile readability | Larger screen symbols, names, and masses; names can wrap instead of being truncated. Telugu font fallbacks and full-name tooltips improve readability. |
| Table structure | Numbered groups and periods, range markers at 57–71 and 89–103, and labeled lanthanide and actinide rows. |
| Grayscale use | State letters on every tile and category abbreviations in printed tiles and their legend identify information without relying on color. |
| Printing | A translated Print / Save PDF button opens the browser print dialog. Print the currently selected language. |
| Keyboard and touch | Element tiles are buttons with descriptive accessible names and visible focus. Enter or Space opens details; the native dialog confines keyboard focus, closes with Escape, and returns focus to the tile. Small screens scroll the table horizontally. |
| Motion and dialogs | Hover zoom applies to mouse devices, respects reduced-motion preferences, and uses a smaller scale. Details scroll on short screens, and the atom diagram uses a light canvas. |

## Printed legend

State markers are `S` (solid), `L` (liquid), `G` (gas), and `?` (unknown).
The state legend translates their meanings into the selected language.

Category abbreviations appear in each printed tile and beside the corresponding
legend label:

| Code | Category |
| --- | --- |
| AM | Alkali metal |
| AE | Alkaline earth metal |
| TM | Transition metal |
| PM | Post-transition metal |
| ML | Metalloid |
| RN | Reactive nonmetal, including halogens |
| NG | Noble gas |
| Ln | Lanthanide |
| An | Actinide |
| ? | Unknown properties |

The existing element data, category classifications, facts, and simplified atom
model are retained. This change concerns presentation and interaction.

## Using the print version

1. Open the page and select English or Telugu.
2. Select **Print / Save PDF**, or use the browser's print shortcut.
3. Use A4 landscape with the page's default margins and scale. Disable browser
   headers and footers for the most space. Choose Save as PDF or a printer.
4. Color backgrounds are optional: borders, dark text, category codes, and
   state markers keep the table usable with white backgrounds or grayscale.

The page requests A4 landscape through CSS. Browser or printer settings can
override this; other paper sizes, scaling, and margins may affect pagination.
An open element dialog closes before printing so it does not cover the table.

## Verification

- Check all 118 unique element tiles, 18 group labels, seven period labels,
  and both detached-series markers.
- Check English and Telugu tile names, legends, controls, document language,
  and accessible labels.
- Use Tab, Enter, Space, and Escape to check tile activation, dialog focus,
  and focus return; check backdrop and close-button dismissal.
- Check a phone-width viewport: the table scrolls horizontally without causing
  the rest of the page to overflow, and the details dialog stays usable.
- Export A4 landscape PDFs in both languages, with backgrounds enabled and
  disabled. Verify a single page, all elements, readable text, no clipped
  columns, visible legends, and hidden controls.
- Check grayscale legibility and reduced-motion behavior.

### Completed checks

Validated locally in Chromium with Playwright on 4 October 2026:

- All 118 unique element buttons, group and period numbers, and series markers
  render with no JavaScript errors.
- English and Telugu translations, accessible names, desktop layouts, and
  mobile scrolling pass. Enter, Space, Escape, focus confinement, focus return,
  close-button dismissal, and backdrop dismissal work.
- The print button calls the browser print action; an open dialog closes before
  printing. Reduced-motion styling disables tile transitions.
- Four PDF exports (English and Telugu, each with backgrounds on and off) each
  contain one A4 landscape page. Print-layout measurements find no overflowing
  tiles or names, and all columns fit within the printable width.
- Desktop, mobile, color-print, and white-background print previews were
  visually reviewed. Category codes and state markers remain visible without
  tile fills. JavaScript syntax and `git diff --check` pass.

## Raspberry Pi deployment

Deployment target: `lipi@192.168.1.13` (`rpi`), serving the page from
`/var/www/lahari/periodic-table-experiment.html` through the `lahari.org`
Apache virtual host.

Current status: **reverted on the Raspberry Pi** on 4 October 2026 at 12:17 IST,
at the owner's request. The server and public HTTPS page now serve the previous
version. The improved HTML is retained in the local backup; the printer
friendly improvements described above are no longer deployed. The working
local page now contains only the background edit described at the top of this
document.

### Initial deployment (historical)

Deployed on 4 October 2026 at 12:13 IST. The updated page was staged and verified
at `/tmp/lahari-periodic-deploy.fT7AX4`, then installed after sudo authentication.
At that time, the local source, installed file, and HTTPS-served page all had
this SHA-256:

```text
6b85a1527ef40e1169aeabf74de50d79ccb103bb5710c1b86ca6e59fee5240e3
```

The installer backed up the previous page to:

```text
/var/backups/lahari/periodic-table-experiment-20261004T064317Z-3880.html
```

The backup checksum matches the previous live page:

```text
34fbe5206eb1e6090fd62db156d054473346df5a6161111015968422870621e2
```

The page was installed with `www-data:www-data` ownership and mode `0644`,
using an atomic rename of a temporary file in the same directory. The
installer verified the installed checksum and includes rollback on checksum
failure.

This is a single-page update; the full-site provisioning script would also
stage unrelated local HTML files. No Apache reload or counter-service restart
was performed.

Initial deployment verification (before the revert):

- `https://lahari.org/periodic-table-experiment.html` returned HTTP 200 and
  matched the local source byte for byte.
- The installed file and rollback backup passed SHA-256 checks.
- Apache and `lahari-counter` both remained active.
- The deployed HTML is the same file validated locally for English and Telugu
  interactions and single-page A4 landscape printing. No physical printer
  verification was performed.

### Server revert

Restored the original page from
`/var/backups/lahari/periodic-table-experiment-20261004T064317Z-3880.html`
using an atomic rename, retaining `www-data:www-data` ownership and mode `0644`.
The improved server version was also saved before restoring it:

```text
/var/backups/lahari/periodic-table-experiment-before-revert-20261004T064753Z-4110.html
```

Revert verification:

- The restored server file, original backup, and public HTTPS response all
  have SHA-256
  `34fbe5206eb1e6090fd62db156d054473346df5a6161111015968422870621e2`.
- The public page returned HTTP 200 after the restore.
- Apache and `lahari-counter` remained active; no service restart was needed.
- The archived local improved HTML has SHA-256
  `6b85a1527ef40e1169aeabf74de50d79ccb103bb5710c1b86ca6e59fee5240e3`.

The server revert is complete. No remaining rollback work is required.
