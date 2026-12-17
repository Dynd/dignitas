# Crown Matcher

Matches sintered zirconia restorations in one overhead photo to the STL files they were milled from, and therefore to the 7-digit case number in each filename. The nesting reports that Oqcam saves automatically narrow the candidates to what was actually milled. No Oqcam API is used.

## Running it

**Packaged program (no Python on the sorting PC).** Build it once: on GitHub's free build service with no Python anywhere ("Building without Python (GitHub)"), or on any PC that has Python ("Building Crown Matcher.exe"). Copy the `dist\Crown Matcher` folder to the sorting PC and double-click **Crown Matcher.exe**.

**From the source folder.** Install Python 3.10 or newer from python.org, then double-click **Start Crown Matcher.bat**. The first start installs the packages in `requirements.txt`. To read picture-only reports this way, Tesseract OCR must also be installed on that PC (see "Building Crown Matcher.exe"; the packaged program carries its own copy).

Either way, the interface opens in your browser and a small console window stays open; close it to quit. Starting the program again while it's open just brings up the existing window. It only listens on this PC (127.0.0.1).

## Settings

**Files.**

- **Photo:** a file, or a folder to use its newest photo. You can also drop a photo onto the viewer.
- **STL folder:** default `Z:\Core Files Alpha\Nest`.
- **Second STL folder** (optional), such as `Milled Cases`.
- **Oqcam reports folder:** default `Z:\Core Files Alpha\OQCAM REPORTS`, subfolders included.
- **Output folder:** each run gets its own dated subfolder.

**Verify with.** Any combination works.

- *STL shape* compares outlines with the design files.
- *Shade* uses the zirconia colour to separate look-alike crowns.
- *Oqcam reports* limits candidates to parts listed in recent nesting reports and uses each puck's shade.

With STL shape off, crowns are grouped by shade and you pick each case. This uses shade colours saved from an earlier full run.

**Sensitivity.** Strict sends more crowns to review; lenient accepts more automatically. Moving it after a run re-sorts the results instantly.

**Advanced.**

- How many days of reports to use (default 3; 0 = all).
- Background: matte board or carbon-fibre board.
- Scale: marker board, or a fixed camera.
- The board size and marker settings.

## Markers

Press **Print markers** (top right). The app opens a Letter-size PDF with the four corner markers.

1. Print it at 100% / Actual size, not Fit to page, and check the 100 mm bar with a ruler.
2. Cut each marker out along the dashed line, keeping the white border.
3. Stick each one in the matching corner of a matte black board, the same way up as on the sheet, with each black square 12 mm in from the board edges.
4. Measure the board and enter its width and height under Advanced.

Each black square must measure 30 mm; if it doesn't, the printer scaled the page.

## Oqcam reports

Point the reports folder at wherever Oqcam's auto-download puts the nesting reports. On each run, the app does the following:

1. Reads every report PDF from the last few days in that folder and its subfolders.
2. Collects each puck's ID, shade and parts: part ID and source filename, which gives the case number.
3. Finds the matching STL files in the STL folder(s).

Only those parts become candidates. Files that were designed but not yet milled are left out.

**Reading the reports.** Oqcam's report PDFs are pictures, so they're read with OCR (Tesseract). PDFs with real text are read directly. Every filename read from a report is checked against the STL files that actually exist:

- An exact match is used first.
- If OCR misread a character, such as the letter O for a zero, the app settles the case number and picks the closest filename within that case.
- A clean case number with no matching file counts as missing. It is never swapped for a similar number.

**Speed.** Each report is read once and remembered (cache in `%APPDATA%\CrownMatcher`), so only new reports cost time. That is about half a second per page.

**Multiple crowns per case.** A case can have several crowns, such as `OM1 1 1927722.stl` and `OM1 2 1927722.stl`. Each is its own candidate. Mixing up two crowns of the same case doesn't count against a match's confidence, since they go to the same case either way.

**Records.** Each run's `batch` folder holds two files:

- `report_parts.csv`: every part found in the reports and which STL it was matched to.
- `batch.json`: the candidate list used for matching.

The Activity panel lists anything worth a look: a filename read differently from the real file, a puck shade that disagrees with the filename's shade, or a name that exists in several folders.

## Finding a case

Type a case number into **Find a case**, or scan the case barcode with a USB barcode scanner. You don't need to click the box first; any digits typed while the app is in front go there.

Every crown of that case lights up in gold and the view zooms to them. The box below it confirms the result, for example "Case 1927722: 2 crowns, #12, #19". Press Esc to clear.

## Reviewing and saving

Click a crown or a row to zoom to it and see its closest cases, its puck and part, how its colour reads against the puck shade, and any other crowns of the same case.

| Key | Action |
|---|---|
| Enter | Accept the suggestion and jump to the next crown that needs review |
| N | Mark no match |
| ↑ ↓ | Move between crowns |
| F | Fit the photo |

**Save results** writes three files to the run folder:

- `matches.csv`: one row per crown.
- `annotated.jpg`: the photo with final labels.
- `sort_list.csv`: one line per case, listing all of its crowns on the board.

## Building Crown Matcher.exe

The build needs one Windows PC with Python and internet, once per update. The sorting PCs need nothing.

1. Install Python 3.10 or newer from python.org (default options).
2. Double-click **Build Crown Matcher.bat**. It does the following:
   - Installs Tesseract OCR with winget if it isn't there. If that fails, install it from https://github.com/UB-Mannheim/tesseract/wiki and run the script again.
   - Creates a private build environment and downloads PyInstaller and the other packages into it.
   - Packages the program, with Tesseract and the interface font inside.
3. When it finishes, it opens the `dist` folder. Copy the whole **Crown Matcher** folder to the sorting PC and run **Crown Matcher.exe** from inside it. The exe needs the files next to it, so copy the folder, not just the exe.

Settings and shade colours live in `%APPDATA%\CrownMatcher`, so they survive updates.

If Windows SmartScreen shows "Windows protected your PC" on first launch, choose More info, then Run anyway. If antivirus quarantines the exe, ask IT to allow the Crown Matcher folder; a code-signing certificate removes this.

## Building without Python (GitHub)

GitHub's free build service can make the same program on its own Windows machines, so no PC in the lab needs Python. The recipe is `.github/workflows/build-windows.yml`.

**First time:**

1. Create a free account at github.com.
2. Click **+** (top right), then **New repository**. Name it `crown-matcher`, choose **Private**, and click **Create repository**. It holds a real report with case numbers, so keep it private.
3. On the new repository's page, click **uploading an existing file**. Drag in everything *inside* the unzipped Crown Matcher folder, including the `.github`, `fonts` and `tests` folders, then click **Commit changes**.
4. Open the **Actions** tab. If GitHub asks, click the button to enable workflows.
5. Click **Build Windows app** on the left, then **Run workflow**, then the green **Run workflow** button.
6. Wait about 10 to 15 minutes for a green check mark.
7. Click the finished run and download **Crown-Matcher-Windows** under Artifacts.
8. Unzip it into a folder named `Crown Matcher` on the sorting PC and run **Crown Matcher.exe** from inside it.

If **Build Windows app** doesn't appear in step 5, the upload skipped the `.github` folder. In that case:

1. Click **Add file**, then **Create new file**.
2. Type `.github/workflows/build-windows.yml` as the name.
3. Paste in the contents of that file and commit.

**Updates:** upload the changed files the same way (**Add file**, then **Upload files**), then run the workflow again.

**Notes:**

- Downloads stay available for 30 days.
- A private repository on a free account includes enough build minutes for many builds a month.
- The build also tests the report reader on the sample report. If that test fails, the run shows a warning and the program is still built.

## Interface font

The interface asks for **TT Norms Pro** first. It's a commercial font, so it isn't included; if it's installed on the PC, the app uses it automatically. Otherwise it uses the bundled **DM Sans**, a similar geometric sans (SIL Open Font License, see `fonts/OFL-DMSans.txt`).

## How matching works

Sintered parts match the STL at 1:1, because the CAM enlargement factor cancels the sintering shrinkage. So absolute size in millimetres is a strong signal once the photo is calibrated by the markers.

For each STL, the program finds the poses it can rest in on a flat surface and renders the top-down outline of each. These renders are cached by file hash.

Each crown in the photo is outlined and measured in mm, and its colour is read in CIELAB. Every crown/STL pair is then scored by outline overlap. The overlap check allows rotation but never mirroring, because a #19 and a #30 are near mirror images of each other. A shade penalty is added on top. One global one-to-one assignment then pairs crowns with parts.

A match is accepted automatically only when the outline fits well and clearly beats the next-best case. Shade colours are learned from the confident matches of each run, under your own lights.

## Photo station (this matters more than the code)

- Use a plain matte black board. The carbon-fibre board works (Background setting), but glare on its weave cuts off pale crowns.
- Use two diffuse light panels or a light tent.
- Mount a fixed camera 80–100 cm above the board, looking straight down.
- Place single crowns the same way up every time, margin-down. An upside-down crown has the same outline as its mirror-image tooth.

## Testing

**Report reader.** `python test_oqcam_reports.py` reads `tests/sample_report.pdf`, a real 7-puck report, with OCR and checks every puck, shade and part. It also tests:

- folder scanning with subfolders, duplicates and the date window
- the read cache
- matching to STL files, including an OCR slip, a missing file, a shade mismatch and a two-crown case

**Matcher.** `python synthetic_test.py --n 60 --seed 1` runs the matcher end to end on generated parts and a simulated photo.

**On real batches.** Run it alongside normal sorting for a few oven batches, then set the sensitivity so that no wrong match is accepted automatically.

## Command line

```
python crown_matcher.py make-mat --path board.pdf              # full printable board (vector PDF)
python crown_matcher.py match photo.jpg <folder with STLs or batch.json> --out results/
```

## Roadmap

- **Live camera.** Watch the board continuously instead of using one photo. Scanning a case barcode would then point at its crowns live, on screen or with a projector. The pieces are in place: every crown's position on the board is known in millimetres, and Find a case already handles one or several crowns per case.
- **Intaglio-up vs occlusal-up classifier.** This would allow any placement and compare the internal margin outline, which is very patient-specific.
- **Optional 3D-scan fallback** for the few ambiguous crowns.
