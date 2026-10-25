# Periodic table screen and print improvements

Updated: 25 October 2026

Page: [`periodic-table-experiment.html`](../periodic-table-experiment.html)

## Current local version

The periodic table now uses a consistent light theme. The title, subtitle,
navigation, legends, educational note, and element details use dark text on
light backgrounds. The existing element category colors are retained; gas
and liquid name colors are darker for better contrast.

- Element names increase from 6.5 px to 9 px on screen, use a bold Arial font
  with Telugu fallbacks, and wrap to show full names. Numbers and masses no
  longer use reduced opacity. Full names also appear in native tooltips.
- The grid sits inside a padded horizontal scroll container. Leftmost and
  rightmost tiles enlarge inward, with enough vertical clearance for the
  first and last rows. Mouse hover zoom is limited to devices with a fine
  pointer; element buttons also support keyboard activation.
- A translated **Print / Save PDF** button prints the selected language.
  Print CSS requests one A4 landscape sheet with 8 mm margins, a solid dark
  title, 6.5 pt names, tile borders, and all 118 elements. Navigation,
  interaction instructions, dialogs, and tile focus outlines are hidden.
- Small screens scroll the table horizontally while the page itself stays
  within the viewport. Element details can scroll on short screens and
  close with Escape. An open dialog closes before printing.

The follow-up changes also include:

- A compact desktop header, reduced table and footer spacing, and tiles that
  place atomic number, state marker, and mass on one line. Element names
  remain 9 px. Short desktop viewports use tighter padding rather than a
  smaller name font.
- Distinct state keys: a blue `G`, orange `L`, slate `S`, and dashed purple
  `?`, with matching name colors and translated text labels. The bulk states
  of short-lived elements 104–118 are shown as unknown rather than presenting
  a predicted state as a measurement.
- A responsive element dialog up to 980 px wide, with a light atom diagram
  and four explanations for every element in English and Telugu: name
  origin, uses, natural occurrence, and how it is obtained. The native dialog
  supports keyboard focus confinement, Escape, backdrop dismissal and focus
  return. On narrow screens it becomes a scrollable single column.
- High-resolution atom drawing on a pale background. Large proton and neutron
  counts appear on separate lines in the nucleus and again in text below it,
  alongside the electron count. Each diagram names an example isotope;
  neutrons are calculated from that isotope's integer mass number, not by
  rounding the element's average atomic mass. Electron-shell populations are
  taken from reference configurations, with superheavy configurations
  explicitly labelled as predictions.

Element profiles were checked against the [Royal Society of Chemistry's
periodic table](https://periodic-table.rsc.org/), with
[IUPAC naming information](https://iupac.org/what-we-do/periodic-table-of-elements/)
and [LLNL's superheavy-element research](https://seaborg.llnl.gov/research/superheavy-element-discovery)
used to check naming and accelerator production details. RSC fact boxes supply
example isotopes and electron configurations; the lawrencium configuration
was also checked against [NIST](https://physics.nist.gov/cgi-bin/Elements/elInfo.pl?element=103).
Profiles link to their sources. Text and data remain embedded in the HTML so
that the page works without fetching external data.

Validated locally in headless Chrome on 25 October 2026:

- All 118 unique element buttons render without JavaScript errors. All 118
  expanded dialogs were opened and checked in each language (236 cards).
- English and Telugu layouts at 1280×720, 1280×768, 1280×800 and 1267×900
  keep the complete table, legends and educational note within the viewport.
  Desktop, 320 px and 390 px mobile, and print layouts have no text escaping
  tiles or intersecting adjacent text fields. Printed Telugu names have extra
  line spacing and bottom padding to preserve their lower marks.
- All name colors have at least 4.6:1 contrast against their tile backgrounds.
  Four state keys have distinct fills/shapes and text labels.
- Hover bounds stay within the scroll container for Hydrogen, Helium,
  Francium, Oganesson, Actinium, and Lawrencium in both languages.
- Language switching, element details, keyboard activation, Escape dismissal,
  focus return, close-button and backdrop dismissal, the print action, and
  dialog dismissal before printing pass. Ten long-name/representative dialogs
  were also checked at 320 px width without horizontal overflow.
- All 118 shell populations sum to the atomic number; example isotope counts
  are valid. Hydrogen-1, iron-56, xenon-132 and oganesson-294 proton/neutron
  counts were explicitly checked. Atom backgrounds are pale in canvas pixels
  as well as CSS.
- Four PDF exports (both languages, with browser background printing enabled
  and disabled) each contain one A4 landscape page. PDFKit rendering was
  used for visual inspection; names, symbols, masses, legends, and the
  educational note remain visible. Category fills request exact printing.
- Desktop, hover, mobile, dialog, and PDF output were visually reviewed.
  `git diff --check` passes. A physical print has not been checked.

For printing, use **Print / Save PDF** and keep A4 landscape at the default
scale. Disable browser headers and footers. Browser and printer settings can
override the page's requested size and margins.

These changes were deployed to the Raspberry Pi on **25 October 2026 at
21:15:21 IST** and are live at
[lahari.org/periodic-table-experiment.html](https://lahari.org/periodic-table-experiment.html).

## Current Raspberry Pi deployment

- Host: `lipi@192.168.1.13` (`rpi`).
- Installed page: `/var/www/lahari/periodic-table-experiment.html`.
- Scope: this one HTML page. No provisioning, Apache configuration, backend
  changes or service restarts were needed.
- Installed size: 215,096 bytes; ownership `www-data:www-data`, mode `0644`.
- The local source, installed file and public HTTPS response match byte for
  byte, with SHA-256:

```text
e67bda18b57fd431b5365659ac1df295f18831b0aca2d20fe8684179fd263af3
```

The existing page was backed up and its checksum verified before the new page
was installed using an atomic rename. The installer also includes rollback
on an installation/checksum failure.

```text
/var/backups/lahari/periodic-table-experiment-20261025T154521Z-216ffc9a.html
```

Backup SHA-256:

```text
34fbe5206eb1e6090fd62db156d054473346df5a6161111015968422870621e2
```

Live checks after deployment:

- Public HTTPS returned HTTP 200 and the expected HTML bytes.
- Apache and `lahari-counter` remained active.
- Headless Chrome loaded all 118 unique elements in both languages without
  JavaScript errors. At 1280×720, the complete table, legends and note fit
  within the viewport in English and Telugu.
- All four state keys rendered with distinct appearances. Hydrogen, iron
  and oganesson cards opened in both languages, with all four explanation
  sections, pale atom backgrounds and correct example-isotope particle
  counts. Escape dismissal worked.
- The live page is the same file used for the earlier local mobile, complete
  card and A4 print checks. No physical printer check was performed.

For rollback, restore the backup through a temporary file in the same docroot,
retain `www-data:www-data` and `0644`, atomically rename it over the page, then
verify the backup digest against both the installed file and the HTTPS response.

The earlier improved version remains preserved in
[`backups/periodic-table-experiment.improved-2026-10-04.html.bak`](../backups/periodic-table-experiment.improved-2026-10-04.html.bak).
The sections below describe that archived version and its historical deployment.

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

## Raspberry Pi deployment on 4 October (historical)

Deployment target: `lipi@192.168.1.13` (`rpi`), serving the page from
`/var/www/lahari/periodic-table-experiment.html` through the `lahari.org`
Apache virtual host.

Historical status: **reverted on the Raspberry Pi** on 4 October 2026 at 12:17 IST,
at the owner's request. At that time, the server and public HTTPS page served
the previous version. The improved HTML was retained in the local backup; its
printer-friendly improvements were no longer deployed. At that time, the working
local page contained only a light background edit. The current local changes
are described at the top of this document.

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
