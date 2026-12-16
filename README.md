# Crown Matcher

Matches sintered zirconia restorations in one overhead photo to the STL files they were milled from, and therefore to the 7-digit case number in each filename.

## The app

There are two ways to run it.

**Packaged program (no Python on the sorting PC).** Build it once, as described under "Building Crown Matcher.exe" below. Copy the `dist\Crown Matcher` folder to the sorting PC and double-click **Crown Matcher.exe**.

**From the source folder.** Install Python 3.10 or newer from python.org, then double-click **Start Crown Matcher.bat**. The first start installs the packages in `requirements.txt`.

Either way, the interface opens in your browser and a small console window stays open; close it to quit. Starting the program again while it's open just brings up the existing window. The app only listens on this PC (127.0.0.1), so nothing is reachable from other computers.

The left panel holds the settings:

- **Files.** The photo (a file, or a folder to use its newest photo; you can also drop a photo onto the viewer), the STL folder (default `Z:\Core Files Alpha\Nest`), an optional second STL folder such as `Milled Cases`, and the output folder. Each run gets its own dated subfolder.
- **Verify with.** *STL shape* compares outlines with the design files. *Shade* uses the zirconia colour to separate look-alike crowns. *Oqcam reports* limits candidates to the pucks milled on the chosen day and checks each file against Oqcam. Any combination works. With STL shape off, crowns are grouped by shade and you pick each case; this uses shade colours saved from an earlier full run.
- **Milling day.** Defaults to yesterday. *Load pucks* lists that day's pucks so you can untick any that aren't in this oven run, or add one that was approved earlier.
- **Sensitivity.** Strict sends more crowns to review; lenient accepts more automatically. Moving it after a run re-sorts the results instantly, without re-running.
- **Advanced.** Background (matte mat or carbon-fibre board), scale (marker mat or a fixed camera), and the mat dimensions.

After a run, the viewer outlines every crown with its case number: green for matched, orange for review, red for no match. Click a crown or a row to zoom to it. The panel then shows its closest cases with outline fit, puck, part, and how its colour reads compared with the puck shade.

Review is keyboard-friendly. **Enter** accepts the suggestion and jumps to the next crown that needs review, **N** marks no match, **↑ ↓** move between crowns, and **F** fits the photo.

**Save results** writes three files to the run folder:

- `matches.csv`: one row per crown.
- `annotated.jpg`: the photo with final labels.
- `sort_list.csv`: one line per case, listing which crowns on the mat belong to it.

The Oqcam API client ID and secret are entered under the Oqcam button in the top right and stored in your Windows profile, not next to the program.

## Command line

The same steps run without the app:

```
pip install -r requirements.txt
python crown_matcher.py make-mat --path sorting_mat.png      # print once, A2, matte, 100% scale
python oqcam_batch.py                                         # yesterday's pucks -> batches/<date>
python crown_matcher.py match photo.jpg batches/2026-12-16 --out results/
```

Without API access, copy the STLs into a folder by hand. Filenames must look like `B1 1927412.stl` or `OM1 2 1927722.stl`.

## Building Crown Matcher.exe

The build needs Python on one Windows PC, once per update. The sorting PCs never need it.

1. On any Windows PC with internet, install Python 3.10 or newer from python.org (keep the default options).
2. Double-click **Build Crown Matcher.bat**. It creates a private build environment, downloads PyInstaller and the other packages into it, and packages the program. It takes a few minutes the first time. You don't need to download PyInstaller yourself.
3. When it finishes, it opens the `dist` folder. Copy the whole **Crown Matcher** folder to the sorting PC (or a shared drive) and run **Crown Matcher.exe** from inside it. The exe needs the files next to it, so copy the folder, not just the exe.

To update later, replace the source files and run the build again. Settings, Oqcam credentials and shade colours live in `%APPDATA%\CrownMatcher`, so they survive updates.

If Windows SmartScreen shows "Windows protected your PC" on first launch, choose More info, then Run anyway. If your antivirus quarantines the exe, ask IT to allow the Crown Matcher folder. Unsigned programs built with PyInstaller occasionally trigger false alarms; a code-signing certificate removes this.

**No PC with Python at all?** `.github/workflows/build-windows.yml` builds the same program on GitHub's Windows machines:

1. Put this folder in a private GitHub repository.
2. Run the "Build Windows app" workflow from the Actions tab.
3. Download the finished program from the run.

The workflow also starts the packaged program once to check that it runs.

## How it works

Sintered parts match the STL at 1:1, because the CAM enlargement factor cancels the sintering shrinkage. So absolute size in millimetres is a strong signal once the photo is calibrated.

For each STL, the script finds the poses it can physically rest in on a flat surface (convex hull plus centre of mass) and renders the top-down silhouette of each pose. Renders are cached by file hash, so each STL is only processed once.

The photo is rectified to a metric top-down view using the four ArUco markers. Each part is then segmented, and its outline (in mm) and median CIELAB colour are measured. Specular highlights, shadows and the rim are excluded from the colour measurement.

Every part/STL pair is scored by silhouette IoU. The search covers in-plane rotations only and never mirrors the shape, because a #19 and a #30 are near mirror images of each other. A shade-colour penalty is added on top. One global one-to-one assignment (the Hungarian algorithm) is then solved, with a "no match" option for foreign objects or broken units.

Each match gets a confidence margin: its lead over the best alternative with a different case number. Confusing two units of the same case doesn't matter for sorting, so those don't count against it. A match is auto-accepted only when the IoU is at least `--ok-iou` and the margin is at least `--ok-margin`; everything else is sent to REVIEW.

Shade colours are self-calibrated. Pass 1 is shape-only. The confident matches from that pass teach the script what each shade looks like under your lights, and pass 2 adds colour. Once the lighting is fixed, you can save a good `shade_refs_learned.json` and reuse it with `--shade-refs`.

## Photo station (this matters more than the code)

Use a plain matte black mat. The carbon-fibre board works with `--texture-mm 1.5`, but its weave plus glare cut off two white units in the sample photo.

Light the mat with two diffuse panels or a light tent. Glare shifts measured colour and breaks segmentation.

Mount a fixed camera 80–100 cm above the mat, looking straight down. A 12 MP or better sensor gives roughly 0.1 mm per pixel over an A2 mat.

The most valuable process change is to place single crowns the same way up every time. Margin-down is the most stable pose. Viewed from above, a crown lying upside down has the same outline as its mirror-image tooth. Consistent placement removes that ambiguity; doing it in software would need an intaglio-visible classifier (see roadmap).

## Validating before you trust it

Run the synthetic test to check that everything works end to end:

```
python synthetic_test.py --n 60 --seed 1
```

Across 4 seeds (240 parts, 66 STLs per batch including 6 decoys), the results were:

| Measure | Result |
|---|---|
| Parts detected | 100% |
| Top-1 correct | 227/240 (95%) |
| Auto-accepted | 80 |
| Wrong auto-accepts | 0 |

Everything else went to REVIEW, with the correct answer usually ranked first. The synthetic parts are smooth blobs, so they are much less distinctive than real crowns. Treat this as a test that the code runs correctly, not as an accuracy estimate.

For real accuracy, run it in shadow mode on 5–10 real oven batches. Technicians sort as usual, you compare their result with `matches.csv`, and then set `--ok-iou` and `--ok-margin` so that wrong auto-accepts stay at zero.

## Oqcam integration

`oqcam_batch.py` follows the uploaded spec ("Oqcam integration API" 5.3.0).

**Credentials.** The API needs an API client ID and secret issued by the Oqcam team; a normal user login won't work. Put them in environment variables (`OQCAM_CLIENT_ID`, `OQCAM_CLIENT_SECRET`) or in `oqcam_config.json` (copy `oqcam_config.example.json`). Never put them in the code. The base URL defaults to `https://panamdl.app.oqcam.com/integration/v1/`. Your user login lives on `panamdl-houston`, so if the API rejects the default, set `OQCAM_BASE_URL` to `https://panamdl-houston.app.oqcam.com/integration/v1/`.

**What it does.** Crowns coming out of the oven were milled the day before. So by default, the script selects every nest approved on the previous calendar day, using this PC's local time. It then does the following:

1. Saves each nest's PDF print report into `reports/`.
2. Reads the puck's real shade from the stock material.
3. Lists every part with its source filename and parses the case number from it.
4. Looks up each part model's imported volume and category.

Approved nests are locked, so their last update is normally the approval. If a puck was approved on an earlier day but milled on that day, add it with `--add`.

Other options:

```
python oqcam_batch.py --list                    # show the selected nests, build nothing
python oqcam_batch.py --date 2026-12-11         # another milling day (e.g. Friday, run on Monday)
python oqcam_batch.py --exclude N-001-5498      # a puck that isn't in this oven run
python oqcam_batch.py --add N-001-5460          # a puck approved earlier but milled that day
python oqcam_batch.py --nests N-001-5471 N-001-5474   # exactly these pucks (IDs, URNs or QR text)
```

**The STL files.** By default, STLs are taken from `Z:\Core Files Alpha\Nest`, searched recursively. The API can't serve STL geometry. Each file is found by name and its volume is checked against the volume Oqcam recorded at import. This catches files that were edited or re-exported under the same name, and picks the right one when the same filename appears twice.

Files move to `Milled Cases` the morning after milling. If you build the batch after that move, add `--stl-root "Z:\Core Files Alpha\Milled Cases"` (`--stl-root` can be repeated). Otherwise those parts are flagged STL NOT FOUND.

If you schedule the script with Windows Task Scheduler, mapped drive letters like `Z:` often aren't visible to scheduled tasks. Use the UNC path (`\\server\share\Core Files Alpha\Nest`) there.

**Output.** The script writes `batches/<milling date>/` containing `batch.json`, `batch_summary.csv`, the report PDFs and copies of the STLs. It flags missing STLs, volume mismatches, filenames without a case number, and filename/puck shade disagreements. `crown_matcher.py` reads `batch.json` automatically: it uses the puck shade and adds the nest and part IDs to `matches.csv`.

**Test without credentials.** `python test_oqcam_batch.py` runs the script against a local mock of the API, seeded with the seven nests from the 2026-12-16 report as the milling day. It covers:

- picking the nests approved on that day and skipping later ones
- paging and `--add`
- report downloads through signed URLs, including a "still generating" retry
- token exchange with a special-character secret
- a missing STL, an edited STL, duplicate filenames and a shade mismatch

## Roadmap

- Intaglio-up vs occlusal-up classifier. The cavity is easy to see in the photo, and it would also let the script compare the internal margin outline, which is extremely patient-specific.
- Review UI showing each REVIEW part next to renders of its top 3 candidates for a one-click pick.
- Optional 3D-scan fallback for the few ambiguous units. Point-cloud to STL registration is close to definitive.
- Output to labels, LIMS, or a projector that shows case numbers directly on the mat.
