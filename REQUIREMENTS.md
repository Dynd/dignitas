# Crown Matcher - standing requirements

The master list of everything that has been decided. Read it before every change, check every
delivery against it, and add to it whenever a new decision is made. Newest decisions win.

## Process
- Every delivery: run the full check list (bottom of this file) on the built screen, not just the code. Check what the user actually sees (pulses, placement, scrolling, overlays), at 1920x1080 and 1366x768, camera on and off, every mode.
- Version numbers: follow the number the user gives; otherwise a minor step for fixes, a larger one for new mechanics. One changelog entry per delivered version (combine when asked). The changelog never mentions Patriot mode or its horn, or pucks.
- Training data: every batch is replayed offline; report honestly what it shows, including when the cause is the set-up or the dates rather than the program.

## General
- One matching logic for photo, live and training mode.
- No manual "confirm" mechanics (no Confirm / Use / Accept / No match buttons, no one-tap or pick-from-three choices).
- Never mention pucks to users. Nesting reports stay experimental and off by default.
- Plain, short English everywhere ("an empty mat", not "the empty mat").
- Never show pixels per mm (or similar technical numbers) on screen or in messages.
- No rows ("Row 3xx", "9xx") anywhere in live or training mode.
- No mention of a carbon fibre board (only one site has one).
- The program stays generic: other labs use other folder structures (main folder with day folders, also named like "12.28") and file names ("A2 (2) 1933913", "ML A2 1934858", "ZA2", "RUSH", "_29_0").
- Nothing is read at start: no photo shown, no STL files read until Match crowns or Start camera (or a date change while the camera runs). Only files in the chosen dates are read.
- No default STL folder; it is remembered once chosen.
- Never shrink or compress training pictures beyond JPEG quality 92 (crops at full resolution).

## Updates
- Releases are published from the GitHub workflow to a separate public repository holding only the finished program (zip), never the source code.
- The program checks at start-up only; a pop-up offers the update (Update now / Later), optional.
- Updating never touches the settings (or anything else in the user's folder).
- The repository is never visible anywhere user-facing (screen, messages, changelog, audit).

## Rejected ideas (don't propose again)
Turning crowns over as a routine step; collecting extra data from live mode; a set-up verdict at Calibrate; a measured marker-size step from the crowns; diagnostics zip; background STL preparation; station set-up export; session overview/export (shelved); a deeper tilt search for unsure crowns (tested: it helped look-alikes as much as the right files); pick-from-three / one-tap alternatives; the Oqcam API; a reference piece; a checkerboard; puck choosers / puck choice; a "Speed" option; shade matching as a main feature (it stays experimental).

## Screen and layout
- No scroll bars where they aren't needed, never a sideways scroll bar; the left panel's last options must always be reachable.
- A very small version number bottom right.
- The next step pulses: Start camera (live/training, until the camera runs), Calibrate (after starting), Match crowns (once a photo is ready). The camera check "Good" pulses green.
- Browse buttons are folder icons where asked (photo, audit folder, training folder) and are greyed out while the Windows dialog opens.
- Advanced order: sensitivity, units, scale and printed marker, the tick options, camera resolution, appearance, audit folder, then Experimental folded (closed) at the very bottom: shade matching and nesting reports (+ small folder box) off by default; crown anatomy ON by default (it has no effect yet); short descriptions.
- Guide box: off by default.
- First run per mode: a tour of at most 3 spotlights, skippable, shown once ("Quick tour" under ? shows it again).
- First run: the marker-size window can't be skipped; it has Print markers, a mm / inches switch and accepts fractions (1 1/2). Only that window marks the marker as measured.
- The guide under ? stays short and current (no rows; explains the camera check).
- No "older copy" banner.

## Learned ranking
- The program learns from all training data: a ranking model trained on every answered crown chooses between each crown's closest candidates (crown_matcher.py: RANK_W / RANK_MU / RANK_SD, trained with train_rank.py). Retrain it with every new training batch and check it batch by batch (each batch judged by a model trained on the others); only ship it if it is better and no batch gets worse.
- It may only change which case is shown first: where it disagrees with the outline alone, the case is shown to be checked - it never makes anything automatic that wasn't before.
- Every measurement is a hint: it can shift a candidate a little (bounded), never rule a file out. The outline matching does most of the work.
- Measurements in use: outline difference and gap, signature fit, boundary distance, overlap, area and size agreement, resting-position likelihood, height, multi-crown case, which side is up (picture vs candidate). Measured but not used until they help in the fair test: resize needed, fine outline detail. Not yet measurable fairly: 'already seen' siblings (training repeats the same crown).

## Smart dates
- Smart is on by default and a lot depends on it: yesterday's workday and the one before, skipping weekends and lab holidays, learned over time from very sure matches.
- In photo mode it follows the photo's date; in live/training mode today.
- Within a session it follows the crowns: when crowns keep coming from before its dates, Smart takes those days in by itself (still Smart).
- The second look (3 workdays before the dates) is a safety net only: less sure, never the main route.

## Photo mode
- Crown list: case and confidence (%), sortable by clicking "Confidence"; no #, no shade.
- Crown details: case, file, file date ("File date"), confidence, the two next most likely cases by confidence; no area, no lead, no buttons.
- Notice bottom right: short, no scroll bar unless "Show the files" is opened: Missing crowns and cases missing a crown, each with "Show the files"; one short line for wrong dates / marker size / patterned background.
- No line of text under the case groups.
- Wrong-dates safeguard: no automatic matches when more than 1 in 5 crowns has no file or the size is bent more than 6 %.

## Live and training mode
- One marker; Calibrate needs an empty mat and refuses otherwise; Calibrate focuses on the marker ("Lock focus and exposure", on).
- The work surface is the mat the marker lies on; anything around it is ignored; nothing bright on the mat is turned into a "ghost" crown.
- Camera checks (up to 3 at once, click for what to do; warnings must stay rare or people ignore them): too dark, marker size? (only after many crowns, size off by more than 7 %), blurry, camera moved, too far (only when extremely far - the marker already handles distance), crown on marker, crowns touching (not bridges), dirty mat (only extreme), uneven light, harsh light, crown at edge, marker, recalibrate.
- Confidence meter for the crown(s) under the camera (red 0 % / no file to bright green 100 %); no placeholder text; confidence kept for every crown.
- Orange crown: a prompt on the picture to turn it upside down.
- Remove confirmed files: on by default, a file leaves only after two new, different crowns; never in training; a crown that clearly fits a removed file still gets it (shown to check), so removal never blocks a right match.
- The station's size correction belongs to the set-up it was learned with (camera height, marker size); a changed set-up starts afresh.
- A message when crowns keep failing and the dates are Manual, or keep coming from before the dates.

## Training mode
- One crown at a time ("This case has 3 crowns, put one crown at a time on the screen"); Recent crowns shows 1/3.
- CORRECT / INCORRECT only when usable; "No file" typed for crowns without a file; the next step shows at once.
- Both sides (on) and side shots (every 4th crown); gold prompts with a slow glow, also as a banner on the picture; "Done - take it away ..." (multi-crown: "This crown is done - take it out of view and put the next crown of case X under the camera").
- Saves crops at full resolution, each empty surface (at most every 10 minutes or after Calibrate), the right STL files, and samples.csv with: what was said, right case, rank, closest 10, confidence, view, crop box, dates chosen, Smart's dates, right file date and age.
- One folder per session, made only at the first answer; a warning near 500 MB.

## Check list before every delivery
1. Matching tests: synthetic board, nesting reports, first training set, a training-batch replay.
2. Photo mode run on the board photo: counts, known crowns, notice length, list sorting, details labels.
3. Live mode with the test camera: camera off text (no overlap), Start camera pulse, confidence meter, no rows, picture checks.
4. Training flow: answer, other side, done message, camera restart.
5. Fresh station: tour, marker window (fractions, inches, print), nothing read at start.
6. Advanced fully reachable in photo and live mode at 1920x1080 and 1366x768.
7. No sideways scroll at three screen sizes; version number visible.
