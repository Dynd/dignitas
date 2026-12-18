# Crown Matcher changelog

Newest first. The same list is shown in the program under ? → Changelog.

## 2.1.0
- Live mode copes with changes to the camera set-up (mat raised or lowered, camera moved): the size is now also fitted to the crowns themselves. After about four crowns the program uses the size at which the session's crowns fit their files best, and keeps adjusting it. With the marker at your 35 mm setting, the second training set now settles at the right size within six crowns.
- Live mode: bridges seen from one side need a clearer lead before they're confirmed automatically (a bridge without a file had slipped through).
- Photo mode: 'Spotlight the selection' under Advanced switches the blur-and-darken highlight on or off (on by default).

## 2.0.0
- Always starts in Dark mode (patriot on July 4th still applies).
- Air horn: the final Confirm button for switching it off waits 10 seconds, with a countdown.
- Cases with several crowns (e.g. A1 1 1929662 and A1 2 1929662): the program counts them and warns when not all crowns of a case are found, in photo mode and in live mode.
- Photo mode: everything except the selected crowns and their immediate surroundings is blurred and darkened.
- Live mode, from the second training set: crowns already lying on the surface are now found (176 of 180 pictures instead of 64); the size correction now depends on how high each crown's outline sits above the surface, which helps a close camera.
- Live mode: the manual focus slider is gone; the camera auto-focuses and locks when it starts ('Auto-focus, then lock' stays).
- The output folder is now the Audit Trail Output Folder: it only receives a daily text file with everything shown under Activity, plus every decision. No other files are written there; camera photos are kept with the program's own data.
- The progress area under Match crowns / Start camera is larger and animated, and also shows STL preparation and camera start-up.
- STL check: when the dates or folders change, the previous check stops at once instead of running on alongside (the cause of it seeming stuck). A warning appears when the dates span more than three workdays or more than ~450 files.
- Help: shorter guide, 'Created by David de Jong', and this changelog.

## 1.9.0
- Camera start rebuilt: settings applied after the first picture, DirectShow first and Windows Media Foundation second, gives up after a minute with a message.
- The camera list never opens cameras (that could reset them); a refresh button next to it.
- Take photo with the camera: choose the camera, wait for its picture, no broken image.
- Phantom 'no file' outlines from the camera re-adjusting brightness or colour are gone.
- The picture indicator watches the marker ('Marker', 'Recalibrate') and lighting, and pulses when there's a problem.
- Patriot mode: air horn decoded in advance (no clipped start), an Air horn switch with three prompts to turn it off, forced on on July 4th.
- Starts in photo mode; browser-tab icon from the Catalis mark.

## 1.8.0
- Patriot mode: no blue tint or floating emojis; air horn on every button press and every identified crown; inches only.
- 'Pan-Am Dental Lab' spelling.
- Scanner: a scan works wherever the cursor is (another field keeps its value).
- Live mode: cameras by name, background camera start, 'Remove confirmed files from the list' (off by default), Clear button, automatic tidying of overlapping outlines, one Calibrate button, picture indicator.
- Camera resolution, focus lock and sensitivity moved to Advanced.
- Photo mode: Take photo with the camera; overview and case groups at the top, the no-match notice at the bottom.

## 1.7.0
- Live mode rebuilt from the first training photos: empty-surface model, work surface found automatically, several crowns at once, turn-over combining both sides, size correction learned per station, focus controls.
- Skip and Ctrl+Z undo; the search bar hidden in live mode.
- Date range (from-to) with 'Usual dates', and a note when crowns have no file and the dates may be the reason.
- Patriot mode added.

## 1.6.0
- Live mode added: camera controls, live picture, answer panel with alternatives, process of elimination, flip for a second look.
- Light mode; transparent logo in both looks; several STL folders; results saved automatically; Advanced holds the output folder.
- Photo mode: click a row in Closest files to choose it, click a crown again to unselect it, no text selection on the photo.

## 1.5.0
- The program's own fast folder browser instead of the slow Windows dialog.
- Progress bar with a time-left estimate; the photo stays still unless 'Zoom to the selection' is on.
- Smarter confidence (stability of the whole board's matching): about three times as many crowns matched automatically.
- Large search bar in the header: scans replace the previous number, a click selects the whole number.
- Bright red outlines for crowns without a file.

## 1.4.0
- Case group buttons 0xx-9xx that highlight a group's crowns and show their last three digits.
- Default day: the previous workday; bridges accepted automatically when clearly ahead; glare stripes trimmed from outlines.

## 1.3.0
- First version tested on a real board photo and real STL files.
- The board is measured from the markers; textured boards detected automatically; scale checked against the STL files; much faster matching.
- Workdays only; Milled Cases as the default folder; shade matching off by default.
- Notice for crowns without a matching file and files without a crown; possible second copies noted.
- STL files prepared in the background on several cores; metric/imperial; '?' help; an older running copy is closed automatically.

## 1.0 - 1.2
- The first versions: matching crowns in one board photo to their STL files by outline, printed corner markers, review screen with closest cases, case search with a barcode scanner.
- Windows program built with PyInstaller, also on GitHub's build service.
- Oqcam API replaced by reading nesting-report PDFs (now an experimental option); shade matching made experimental; one STL folder with a day selection; crowns may lie any way up.
- Dark interface in the Catalis style, bold text, Catalis logo.
