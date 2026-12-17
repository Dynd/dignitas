# Crown Matcher

Matches sintered zirconia restorations in one overhead photo to the STL files they were milled from. The goal is the 7-digit case number in each file name.

## Running it

**Packaged program (no Python on the sorting PC).** Build it once, either on GitHub's free build service with no Python anywhere (see "Building without Python (GitHub)"), or on any PC that has Python (see "Building Crown Matcher.exe"). Copy the `Crown Matcher` folder to the sorting PC and double-click **Crown Matcher.exe**.

**From the source folder.** Install Python 3.10 or newer, then double-click **Start Crown Matcher.bat**.

Either way, the interface opens in your browser. A small console window stays open; close it to quit. The program only listens on this PC.

## Settings

**Files**

- **Photo.** A file, or a folder to use its newest photo. You can also drop a photo onto the viewer.
- **STL folder.** Default `Z:\Core Files Alpha\Milled Cases`.
- **Day.** Defaults to the previous workday, because the crowns coming out of the oven were designed on that day and the one before. Only STL files saved on the chosen workday and the workday before are read (Monday reaches back to Friday, plus anything saved over the weekend). ‹ › step by workdays; Today jumps to today.
- **Output folder.** Each run gets its own dated subfolder.

**Sensitivity.** Strict sends more crowns to review; lenient accepts more automatically. Moving it after a run re-sorts the results instantly.

**Advanced**

- **Units:** metric (mm) or imperial (in), for every length shown and entered.
- **Printed marker:** what one printed marker measures across its dashed outline (38 mm / 1.50 in at true size). If your printer shrank the sheet, enter what you measure. The program also checks the scale against the STL files and corrects it if it's clearly off.
- **Measure the board from the markers** (on by default): no need to measure the board or place the markers precisely.
- **Experimental options, both off by default:**
  - *Shade matching* compares each crown's colour with the shade in the file name.
  - *Nesting reports* limits candidates to parts listed in nesting report PDFs (see below).
- **Background:** automatic (default), matte, or carbon fibre.
- **Scale:** marker board, or a fixed camera.
- **Board size**, only used if you turn off measuring the board from the markers.

## File names

- The **shade** is the text before the first space, e.g. `OM1`, `A3.5` or `B1`.
- The **case number** is the 7-digit number. This is what the program matches between the STL files and the photo.
- A small number between them tells units of one case apart. For example, `OM1 1 1927722.stl` and `OM1 2 1927722.stl` are two crowns of case 1927722.

Each file is its own candidate. Mixing up two crowns of the same case doesn't count against a match's confidence, because both go to the same case. Files without a 7-digit number are skipped.

## Reading only two days of STL files

The STL folder holds thousands of files, so the program reads only those dated on the chosen day or the day before:

- It goes by each file's "date modified". Moving a file between folders keeps that date.
- It lists the folder's file names and dates without opening any file. Only the files in the window are read.
- A subfolder that hasn't changed since before the window can't hold files from those days, so it isn't entered.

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

Browse opens the program's own folder browser: drives and common folders as shortcuts, a path box you can type or paste into, and a filter. It opens network folders with thousands of files quickly. The standard Windows dialog is still available from the browser's "Windows dialog" button.

## Results and notices

After a run, a notice at the top of the results says how many crowns have **no matching STL file** (outlined in red on the photo) and lists any **files that weren't found on the board**. A crown that fits a file another crown already took, just as closely, is noted as a possible second copy.

The program prepares the chosen day's STL files in the background as soon as it opens (status under Day), so Match crowns usually doesn't wait for them. Each file is prepared once and remembered.

## Laying out crowns

Crowns can lie any way up: on the margin, on the occlusal surface, or on their side. For every STL, the program works out each position the crown can rest in and compares the photo against all of them. Keep the crowns from touching each other.

One limit to know about: a crown lying upside down has the same outline as its mirror-image tooth (for example #19 and #30). If both are in the same batch, those crowns are marked for review instead of being guessed.

## Finding a case

The search box at the top takes a typed, pasted or scanned case number (USB barcode scanners work: they type the digits and press Enter). You don't need to click the box first. Every crown of that case lights up on the full photo, and the box shows which crowns they are, e.g. "2 crowns: #12, #19". Each new scan or paste replaces the previous number automatically, and clicking the box selects the whole number for copying. Press Esc to clear.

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

**Save results** writes three files to the run folder:

- `matches.csv`: one row per crown.
- `annotated.jpg`: the photo with final labels.
- `sort_list.csv`: one line per case, listing all of its crowns.

## Nesting reports (experimental)

Turn this on under Advanced and choose the folder with the nesting report PDFs (subfolders are searched).

For the chosen day and the day before, the program reads each report's pucks and part file names. Only those parts become candidates, and each puck's shade is used.

The report PDFs seen so far are pictures of the pages. They are read with OCR (Tesseract), which the packaged program includes when it was available at build time. Every file name read from a report is checked against the real STL files from those days:

- If OCR misread a character, the program settles the case number first and then picks the closest file name within that case.
- A clean case number with no matching file is never swapped for a similar one.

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

The header shows the Catalis Dental Lab Partners logo exactly as supplied, on a white plate, built into the interface so it always shows.

If an older copy of Crown Matcher is still running when you start a new version, the new one closes it first. If the screen ever says an older copy is running, close every Crown Matcher window and start it again.

The interface font is TT Norms Pro if it's installed on the PC; otherwise the bundled DM Sans (SIL Open Font License, `fonts/OFL-DMSans.txt`).

## How matching works

Sintered parts match the STL at 1:1, because the CAM enlargement factor cancels the sintering shrinkage. So size in millimetres, calibrated by the markers, is a strong signal.

For each STL, the program renders the top-down outline of every resting position. Each crown in the photo is outlined in millimetres and compared with every candidate outline, allowing any rotation but never mirroring.

One assignment for the whole board then pairs crowns with files. A match is accepted automatically when the outline fits closely and the match is stable: taking that case away from the crown would make the best arrangement of the whole board noticeably worse. That is smarter than comparing a crown with its runner-up alone, because a runner-up file that clearly belongs to another crown doesn't make the match doubtful.

## Testing

- `python test_nest_reports.py` tests:
  - the file-name rule
  - the two-day window, including skipping old subfolders
  - the experimental report reader, on a real sample report
- `python synthetic_test.py --n 60 --seed 1` runs the matcher on generated crowns lying in random positions.

Before relying on it, run it alongside normal sorting for a few oven batches, then set the sensitivity so that no wrong match is accepted automatically.
