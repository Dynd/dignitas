# Crown Matcher

Matches sintered zirconia restorations in one overhead photo to the STL files they were milled from. The goal is the 7-digit case number in each file name.

## Running it

**Packaged program (no Python on the sorting PC).** Build it once, either on GitHub's free build service with no Python anywhere (see "Building without Python (GitHub)"), or on any PC that has Python (see "Building Crown Matcher.exe"). Copy the `Crown Matcher` folder to the sorting PC and double-click **Crown Matcher.exe**.

**From the source folder.** Install Python 3.10 or newer, then double-click **Start Crown Matcher.bat**.

Either way, the interface opens in your browser. A small console window stays open; close it to quit. The program only listens on this PC.

## Live mode

Switch **Live** on in the top bar. The screen changes for working with a fixed camera: camera controls on the left, the live picture in the middle and the latest answer on the right. The STL folders, dates and sensitivity are shared with photo mode; the search bar isn't needed and is hidden.

**Setting up (once per station)**

1. Plug in the camera by USB and choose it under **Camera → Source** (choosing another camera while one runs switches to it straight away); cameras are listed by name, without opening them. If the list looks wrong (after plugging a camera in or out), press the round-arrow button next to it. Press **Start camera**. A 4K camera can take a while to deliver its first picture; the program tries DirectShow first, then Windows Media Foundation, and gives up after a minute with a message instead of hanging.
2. Take all crowns out of view (Calibrate needs an empty mat and refuses otherwise). Keep one printed marker in a corner of the view - live mode needs only one (photo mode needs four). Cut it out along its dashed line, keeping the white border, not along the black square - clear the surface and press **Calibrate** (it pulses after the camera starts until you do). In one go it lets the camera focus, locks focus and exposure, reads the scale from the marker and learns what the empty surface looks like. Press it again whenever the set-up changes. **Camera settings…** opens the driver's own controls.
3. Enter the marker's measured size under Advanced → Printed marker (the program also fits the size to the crowns, see Size below).
4. The word under Calibrate says how the picture looks for matching ("Good", or e.g. "Too bright", "Blurry", "Too far", "Lighting", "Crown detail" when crowns are too dark for a clean outline, "Cut markers" when markers are still on the print sheet, "Uneven light", "Harsh light", "Crown at edge", "Crowns touching", "Dirty mat", "Camera moved", "Camera too far", "Too dark", "Crown on marker", "Marker" when the marker isn't visible, "Recalibrate" when the marker looks a different size because the camera moved). It only turns orange or red, and pulses slowly, when something really gets in the way; several problems show at once (up to three, most serious first); it never stops anything. Click a word for what to do.

Under Advanced (live mode): **Camera resolution**, **Lock focus and exposure** (on by default) and **Remove confirmed files from the list** (off by default: STL files always stay available, even after their crown was taken away).

**Sorting**

1. Place crowns under the camera, one or several at a time. When they're still, each one gets its outline, case number and row ("row 3xx") on the picture; the right side shows the latest one large, with closer alternatives.
2. When a crown is orange, a prompt on the picture asks to turn it upside down: the program then combines both sides. With **Remove confirmed files from the list** switched on, taking a crown away also confirms it.
   - **Green:** matched; taking it away confirms it.
   - **Orange:** two cases are close. Turn it over, or click the right case.
   - **Red:** no STL file in the chosen dates fits it; the message says whether the dates may be the reason.
3. Click another case to choose it; Enter confirms the suggestion and Ctrl+Z undoes the last confirmation. Click a crown under Recent crowns to correct it.
4. **Clear** (C) wipes the live view and looks at the surface afresh. The program also tidies up by itself: outlines that overlap are reduced to the newest, the view is looked at again every few seconds, and if many unexplained shapes pile up at once it starts over.
5. No two crowns on the surface are given the same file.

Every live crown (identified, confirmed, taken away, cleared) is recorded in the audit trail.

**Size.** The marker gives the first estimate of the scale. Because set-ups vary (the mat raised or lowered, the camera moved, crowns standing above the marker's level), the program also fits the size to the crowns themselves: after about four crowns it uses the size at which the session's crowns fit their STL files best, keeps adjusting it as more crowns come, and remembers it for the station. The line under the camera controls shows "size fitted from N crowns".

**How it sees crowns.** A crown is whatever is new and brighter or differently coloured on the work surface, compared with the learned empty surface. That works with any surface colour and lighting, and ignores shadows, hands and anything off the surface (the program finds the smooth work area by itself, so a carbon-fibre desk edge or the camera stand is left out). Crowns stand a few millimetres above the marker, so the camera sees them about 3 % too large; the program corrects for this, keeps refining the correction from each confirmed crown, and remembers it for the station.

**Tested on the training photos** (25 pictures of 12 crowns, two sides each): every crown was found; from one side, the right case came first for 20 of 23 crowns and was among the top three for all 23; with both sides, all 11 crowns that have an STL file were right. Played as a session, 9 were confirmed automatically, all correctly, and none wrongly. One side alone is judged more strictly than a whole board, because with the photo-mode limits 3 of the 25 pictures were confirmed as the wrong case.

`python test_live.py <STL folder> <folder with camera pictures> --marker-outline 35` replays camera pictures named after their case (e.g. `1927396 (1).jpg`, `1927396 (2).jpg`) as a live session and reports the results.

The program always starts in photo mode. Your choices (look, folders, camera, options) are remembered. See `CHANGELOG.md` (or ? → Changelog in the program) for what changed in each version.

## Settings

**Files**

- **Photo.** The photo of the board, or a folder (its newest photo is used); Browse opens the Windows dialog. You can also drag a photo onto the viewer, or press **Take photo with the camera…**: choose the camera, wait for its picture and take the photo. A new photo shows in the viewer straight away; Match crowns adds the outlines. **Calibrate** (next to it) opens the camera, lets it focus, locks focus and exposure and checks that all four markers are in view.
- **STL files.** One or more folders (default `Z:\Core Files Alpha\Milled Cases`); **+ Add folder** adds another.
- **Dates.** **Smart** (the default) picks them by itself: yesterday's workday and the one before, skipping weekends and lab holidays ("Skip holidays" under Advanced), and adjusted over time to how old the files of surely matched crowns usually are (learned from counting only; at least 2 and at most 6 workdays). Changing the dates by hand switches to **Manual**; a note then says roughly how much accuracy wider dates cost, worked out instantly without reading files. A crown without a clear match is also compared with the files of the 3 workdays before the dates (the **second look**, prepared in the background); a file from there is only taken if it fits clearly better.
- **STL folder.** Empty until you choose one (then remembered). Choose the main folder. If it holds one folder per day, only the day folders for the chosen dates are opened - folders named after a date ("2026-12-21", "12-21-2026", or just "12.28") are judged by their name, others by their date. STL files without a 7-digit case number (jaw scans, models) are left out.
- **Audit Trail Output Folder** (under Advanced): the program writes one text file per day there, "Crown Matcher audit trail YYYY-MM-DD.txt", with everything shown under Audit plus every decision (runs, automatic matches, confirmations, live crowns, clears). Nothing else is written there; photos taken with the camera are kept with the program's own data.

**Sensitivity** (under Advanced, both modes). Strict sends more crowns to review; lenient accepts more automatically. Moving it after a run re-sorts the results instantly.

**Advanced**

- **Remove confirmed files from the list** (live mode, on by default): a crown's file leaves the list once two new crowns have turned out to be other crowns; a crown put back to re-check is still recognised (and restarts the count). Changing the dates doesn't undo it, and the second look never brings a removed file back. Never used in training mode.
- **Include crown anatomy** (on by default): groundwork for comparing cusps, fissures and the cavity; no effect until the camera shows surface detail.
- **Appearance:** dark (default), light, or patriot (flag stripes, a flag and an eagle, and an air horn on every button press and every crown identified; inches only while it's on). Patriot mode is switched on automatically on July 4th. Its **Air horn** switch turns the horn back on with one click; turning it off takes three confirmations, and the last Confirm button only becomes available after a 10-second countdown.
- **Units:** metric (mm) or imperial (in), for every length shown and entered.
- **Printed marker:** what one printed marker measures across its dashed outline (38 mm / 1.50 in at true size). If your printer shrank the sheet, enter what you measure. The program also checks the scale against the STL files and corrects it if it's clearly off.
- **Measure the board from the markers** (on by default): no need to measure the board or place the markers precisely.
- **Experimental options, both off by default:**
  - *Shade matching* compares each crown's colour with the shade in the file name.
  - *Nesting reports* limits candidates to parts listed in nesting report PDFs (see below).
- **Scale:** marker board, or a fixed camera.
- **Board size**, only used if you turn off measuring the board from the markers.

## File names

- The **shade** is the text before the first space, e.g. `OM1`, `A3.5` or `B1`.
- The **case number** is the 7-digit number. This is what the program matches between the STL files and the photo.
- A small number between them tells units of one case apart. For example, `OM1 1 1927722.stl` and `OM1 2 1927722.stl` are two crowns of case 1927722.

Each file is its own candidate. Mixing up two crowns of the same case doesn't count against a match's confidence, because both go to the same case. Files without a 7-digit number are skipped.

## Training mode

? → **Training** turns the live screen into a quick way to collect examples for improving the program: the live picture, the program's answer in large print, and two buttons.

- **CORRECT** (Enter, the large gold button under the picture): the answer was right.
- **INCORRECT** (Backspace, the large button next to it): scan or type the right case number - or type "No file" for a crown without an STL file - and press Enter.

The right side shows **How sure the program is** for each kind of crown and each position (right side up, upside down, on its side; plus an estimate for the number of files when the dates are wider than usual) (crowns without an STL file, look-alikes, front teeth and small crowns, cases with several crowns, everyday crowns, bridges), as a percentage with the least sure at the top. It starts from the program's results on the training pictures so far and takes today's answers into account; it is updated with each version.

If the right case's STL files aren't in the chosen dates, the program looks the case up by name in the STL folders (outside the dates too), uses those files from then on and says so; if there is no file at all, it says that.

Each answer saves a crop around the crown at the camera's full resolution (the crown plus 12 mm, no extra compression; named after the right case, e.g. `1929662 (2).jpg`), each learned empty surface once (`empty surface 1.jpg`, ...), the right case's STL files (and the file of the case it was mistaken for) and a line in `samples.csv`: what the program said, the right case, whether the right case was in the dates, its rank, the 10 closest files, the outline difference and lead, the size, the number of files in the dates, which side was photographed and where the crop sits in the full picture.

**Both sides** (on by default): the moment you answer, the screen says "Saved - now turn this crown over"; once the crown has been moved and looked at again, that side is saved with the same answer (`... other side.jpg`), with the program's own first answer for it, and the screen says "Done - take it away and place the next crown". **Side shots** (on by default): every 4th crown it also asks to lay the crown on its side (`... side.jpg`). Skip (Esc), or taking the crown away, leaves the extra picture out. Cases with several crowns: put one crown at a time on the screen. Training mode never removes files from the list.

The right side also shows a Recent crowns list and the size of this session's training folder, with a warning when it gets close to the 500 MB that can be uploaded at once.

## Sprue leftovers

A crown is cut free from the milled disc, and a short stub of the connector (sprue) can stay on it. Seen from above it's a small knob on a narrow neck at the edge of the outline, which the STL file doesn't have. When the program sees such a knob, it compares the crown both with and without it and uses whichever fits each file better, in every mode.

## Cases with several crowns

A case can have several crowns, one STL file each, e.g. `A1 1 1929662.stl` and `A1 2 1929662.stl`. The program treats each file as its own crown but knows they belong together. A crown is never counted twice: crowns of one case are told apart by their own files, and in live mode a second crown of a case is given the other unit's file when it fits about as well (the same crown put back keeps its file). It warns when a case has several files but not all of its crowns were found:

- **Photo mode:** the notice at the bottom right lists the cases that are missing a crown and which file wasn't found; a selected crown shows "2 of 3 found on this board" and the missing file; searching a case says how many of its crowns are missing.
- **Live mode:** the answer says "This case has 2 crowns: 1 seen so far", and Recent crowns shows 1/2.

## Camera focus

**Lock focus and exposure** (Advanced, on): Calibrate first finds the marker, then steps the camera's focus and keeps the setting at which the marker is sharpest - so the focus is on the mat, never on a carpet or the room behind it, which autofocus sometimes picks. A camera whose focus can't be set keeps focusing by itself. Off: the camera adjusts focus and exposure by itself.


By default the camera keeps focusing by itself; Calibrate locks only exposure and white balance. A hand in the picture can pull the focus, so a still picture is only matched once the marker (always in view, always sharp-edged) is sharp again - the program waits up to 3 seconds, showing "Focusing". **Lock focus after Calibrate** (Advanced, off) locks the focus too, for cameras whose focus wanders.

## Photo mode surface

Lay the crowns on a plain, dark mat with the four markers on it. On a patterned surface (wood grain, print, scratches) far more objects than crowns are found; the notice then says so.

## Marker size (first run)

After the first tour the program asks for the size of one cut-out marker, measured with a ruler from dashed line to dashed line (38 mm when printed at 100 %). It can't be skipped: every crown is measured from the markers, and a marker printed with "Fit to page" is the most likely reason crowns don't match. The window has its own **Print markers** button for stations without markers yet. Change the size later under Advanced → Printed marker.

## Learned ranking

The program learns from the training data: a ranking model, trained on every answered crown, chooses between each crown's closest candidates. It uses what the outline comparison measures (difference, signature fit, boundary distance, overlap, size agreement, how likely the resting position is, height, cases with several crowns) and a hint which side is up (the picture against how each candidate would lie). Everything it adds is a hint: it can shift a candidate a little but never rules a file out, and where it picks another case than the outline alone, that case is shown to be checked. It is retrained with each new training batch (tools/train_rank.py).

## Updates

At start-up each installed copy checks whether a newer version has been published and, if so, offers it in a pop-up (Update now / Later). Updating downloads the zip, closes the program, copies the new program files over the program folder and opens it again. Settings, the marker size, learned values and the outline cache are in the user's folder (%APPDATA%\CrownMatcher) and are never touched. Without internet nothing happens. Keep the program folder somewhere the user can write to (not Program Files).

Publishing (admin, one-time set-up): releases go to a separate public repository that holds only the finished program. Create a fine-grained personal access token with "Contents: read and write" on that repository only, and add it to the source repository as the Actions secret RELEASES_TOKEN. Then every "Run workflow" (with Publish ticked) builds the program and publishes it as a release; the version number comes from crown_matcher_app.py, so each release needs a new version number.

## Starting up and the quick tour

The program starts in photo mode with an empty photo box and reads nothing yet: STL files are read when you press **Match crowns** or **Start camera**. The first time each mode is opened, a short tour (up to three spotlights) shows where to start; **Skip** ends it, and **? → Quick tour** shows it again.

## One matching logic

Photo mode, live mode and training mode find the crowns differently (a board photo with four markers, or a camera over an empty surface), but from the crown outlines onwards they use exactly the same functions in `crown_matcher.py`: the size model (how much larger a crown looks the higher its outline sits above the surface), fitting the size to the crowns, comparing outlines with every resting position of every STL file, and the judge that decides (one-to-one assignment, confidence as the lead, limits for bridges and front teeth, 'no file'). A crown judged alone needs a clearer lead than one judged on a full board, by one rule for all modes. Improvements to matching therefore always reach every mode.

## Finer outline comparison

Live and training mode compare outlines at 0.05 mm: the camera sees about 16 pixels per mm, crowns are measured at 20 pixels per mm and the STL outlines are drawn at the same resolution. Photo mode compares at 0.1 mm, because a phone photo of a whole board holds no finer detail. Each STL file is drawn at both resolutions when it's prepared (once; the result is remembered), so either mode can use it straight away. Below about 0.05 mm there is nothing more to gain: a zirconia crown's edge is slightly translucent and the crown itself differs from its STL by a few hundredths of a millimetre after milling and sintering.

## Shade matching (experimental)

When switched on (Advanced → Experimental), a crown's colour helps break ties between look-alikes. Each shade's colour is learned live from the crowns matched with 90 % confidence or more in the current session (live, training) or on the current board (photo), relative to the marker's white border. A shade only counts once two sure crowns of it have been seen, and nothing is kept between sessions - so a different camera, lamp or location simply builds its own baseline and nothing goes stale. Works best with soft, diffuse light; overexposed (pure white) crowns carry no colour.

## Guide box

Off by default (Advanced → Guide box). When on, in live and training mode a thin black box marks the middle of the camera picture (the middle ninth). Place crowns inside it: there the lens distorts least and the perspective effect (higher crowns looking larger) is smallest. Switch it off under Advanced → Guide box.

## Selecting crowns in photo mode

When crowns are selected, searched or shown as a case group, everything else on the photo is blurred and darkened, except a margin of about 9 mm around each selected crown, so they stand out but you can still see where they lie on the board. This spotlight can be switched off under Advanced → Spotlight the selection.

## Reading only the chosen dates

The STL folder holds thousands of files, so the program reads only those dated within the chosen range (it has to see the folder's list of names and dates, but it never opens a file outside the range):

- It goes by each file's "date modified". Moving a file between folders keeps that date.
- It lists the folder's file names and dates without opening any file. Only the files in the window are read.
- A subfolder that hasn't changed since before the window can't hold files from those days, so it isn't entered.

If the dates or folders change while files are being prepared, the earlier preparation stops at once, so several checks never pile up. A warning appears under the dates when they span more than three workdays or more than about 450 files (an average day has up to ~200).

Each STL is processed once. Its outlines are remembered by name, size and date, so later runs reuse them.

## Markers

Press **Print markers** (top right). The app opens a Letter-size PDF with the four corner markers.

1. Print at 100% / Actual size, not Fit to page.
2. Cut out the markers along the dashed lines, keeping the white border.
3. Stick one near each corner of the board, the same way up as on the sheet. The exact positions don't matter.
4. Measure one marker across its dashed outline. It should be 38 mm; if it isn't, enter your measurement under Advanced, Printed marker.

## Progress

After pressing Match crowns, the bar under the button shows what the program is doing and about how long is left. The estimate learns from earlier runs on the same PC.

## Choosing folders

Every Browse button opens the Windows dialog (shown from inside the program, so it opens at once). You can also type or paste a path into the box.

## Results and notices

After a run, a notice at the top of the results says how many crowns have **no matching STL file** (outlined in red on the photo) and lists any **files that weren't found on the board**. A crown that fits a file another crown already took, just as closely, is noted as a possible second copy.

The program prepares the STL files for the chosen dates in the background as soon as it opens or the dates or folders change (status under the Match crowns or camera button), in both modes, so Match crowns usually doesn't wait for them. Each file is prepared once and remembered.

## Laying out crowns

Crowns can lie any way up: on the margin, on the occlusal surface, or on their side. For every STL, the program works out each position the crown can rest in and compares the photo against all of them. Keep the crowns from touching each other.

One limit to know about: a crown lying upside down has the same outline as its mirror-image tooth (for example #19 and #30). If both are in the same batch, those crowns are marked for review instead of being guessed.

## Finding a case

The search box at the top takes a typed, pasted or scanned case number. A USB barcode scanner works wherever the cursor is: its digits arrive a few milliseconds apart, so the program recognises a scan even if the cursor is in another field (that field keeps its value) and puts the number in the search box. You don't need to click the box first. Every crown of that case lights up on the full photo, and the box shows which crowns they are, e.g. "2 crowns: #12, #19". Each new scan or paste replaces the previous number automatically, and clicking the box selects the whole number for copying. Press Esc to clear.

The photo stays still while you search, pick a case group or click through the list; only the highlighting changes. Zoom with the mouse wheel or the + and - buttons. If you prefer the photo to zoom onto whatever you select, turn on **Zoom to the selection** under Advanced.

## Case groups

Under Find a case, the ten buttons **0xx** to **9xx** group crowns by the first of their case number's last three digits: 1927349 belongs to 3xx, 1928056 to 0xx. Click one to highlight every crown in that group, list only those, and show their last three digits on the photo; click it again (or press Esc) to show everything. Each button shows how many crowns are in its group.

## Reviewing and saving

Click a crown or a row to zoom to it and see its closest cases. The panel also shows any other crowns of the same case.

| Key | Action |
|---|---|
| Enter | Accept the suggestion and jump to the next crown that needs review |
| N | Mark no match |
| ↑ ↓ | Move between crowns |
| F | Fit the photo |

Every run and decision is recorded in the audit trail (see Settings → Audit Trail Output Folder).

## Nesting reports (experimental)

Turn this on under Advanced and choose the folder with the nesting report PDFs. Every subfolder is searched; only PDF files are read (the .nc files next to them are ignored). Reports are read with OCR (Tesseract is included in the program). Any nesting software whose reports list the STL file names works.

The reports quietly help matching in photo, live and training mode alike: once a couple of crowns are surely matched, the files that were milled together with them get a small advantage over look-alikes from elsewhere. Nothing is asked and nothing is left out - files missing from the reports are never put at a disadvantage, so a report that failed to export does no harm.

## Building Crown Matcher.exe

This needs one Windows PC with Python and internet, once per update.

1. Install Python 3.10 or newer from python.org.
2. Double-click **Build Crown Matcher.bat**. It creates a private build environment and packages the program with its font, logo and, if it can install it, Tesseract.
3. Copy the whole `dist\Crown Matcher` folder to the sorting PC.

Settings live in `%APPDATA%\CrownMatcher`, so they survive updates. If Windows SmartScreen warns on first launch, choose More info, then Run anyway.

## Building without Python (GitHub)

**First time**

1. Create a free account at github.com.
2. Click **+**, then **New repository**. Name it `crown-matcher`, choose **Private**, and create it.
3. Click **uploading an existing file**. Drag in everything inside the unzipped Crown Matcher folder, including the `.github`, `branding`, `fonts` and `tests` folders, then click **Commit changes**.
4. Open **Actions**, then **Build Windows app**, then **Run workflow**. Wait for the green check mark, about 10 to 15 minutes.
5. Download **Crown-Matcher-Windows** under Artifacts and unzip it into a folder named `Crown Matcher` on the sorting PC.

If **Build Windows app** doesn't appear, the upload skipped the `.github` folder:

1. Click **Add file**, then **Create new file**.
2. Name it `.github/workflows/build-windows.yml`.
3. Paste in that file's contents and commit.

**Updates.** Upload the changed files, then run the workflow again. Downloads stay available for 30 days.

## Branding

The header shows the Catalis Dental Lab Partners logo with a transparent background, built into the interface so it always shows: in light mode in its original colours, in dark mode with the lettering in white.

If an older copy of Crown Matcher is still running when you start a new version, the new one closes it first. If the screen ever says an older copy is running, close every Crown Matcher window and start it again.

The interface font is TT Norms Pro if it's installed on the PC; otherwise the bundled DM Sans (SIL Open Font License, `fonts/OFL-DMSans.txt`).

## How matching works

Sintered parts match the STL at 1:1, because the CAM enlargement factor cancels the sintering shrinkage. So size in millimetres, calibrated by the markers, is a strong signal.

For each STL, the program renders the top-down outline of every resting position. Each crown in the photo is outlined in millimetres and compared with every candidate outline, allowing any rotation but never mirroring.

One assignment for the whole board then pairs crowns with files. A match is accepted automatically when the outline fits closely and the match is stable: taking that case away from the crown would make the best arrangement of the whole board noticeably worse. That is smarter than comparing a crown with its runner-up alone, because a runner-up file that clearly belongs to another crown doesn't make the match doubtful.

## Testing

- `python test_nest_reports.py` tests:
  - the file-name rule
  - the date window, including skipping old subfolders
  - the experimental report reader, on a real sample report
- `python synthetic_test.py --n 60 --seed 1` runs the matcher on generated crowns lying in random positions.
- `python test_live.py <STL folder> <camera pictures>` replays camera pictures as a live session (see Live mode).

Before relying on it, run it alongside normal sorting for a few oven batches, then set the sensitivity so that no wrong match is accepted automatically.
