# Crown Matcher changelog

Newest first. The same list is shown in the program under ? → Changelog.

## 3.1.1
- Updates: the check at start-up now also finds a new version that was marked as a pre-release, and writes what it found to the Audit ('version 3.1.2 is available', 'up to date', 'no published version with the program zip attached', or that the update page couldn't be reached). The pop-up waits up to a minute for the check.

## 3.1.0
- The learned ranking now also uses a hint which side of the crown is up: the picture (a darker middle means looking into the cavity) against how each candidate would have to lie. It agrees with the right file 87 % of the time where both are clear. Each batch judged by a model trained on the other batches: 66 % right first instead of 62 % with the outline alone, and no batch did worse. In the replays no crown was confirmed wrongly.
- All new measurements are hints: they can shift a candidate a little but never rule a file out, and where the learned ranking picks another case than the outline alone, that case is shown to be checked. The outline matching still does most of the work.
- Also measured, but not used yet because they added nothing in the test: how much each file had to be resized, and the fine detail of the outline. They are re-tested with every new training batch.
- After updating, every STL file is prepared once more (how each resting position lies is now stored with it).

## 3.0.0
- Updates: at start-up the program checks whether a newer version has been published. If so, a pop-up offers it - 'Update now' or 'Later'. Updating downloads the new version, closes the program, swaps in the new program files and opens it again. Settings, the marker size, everything learned and the prepared outlines are kept: they live in the user's own folder, not in the program folder. Without internet nothing happens.
- Learned ranking (from 2.12.0): the program learns from every training batch - a model trained on all answered crowns chooses between each crown's closest candidates, and only ever changes which case is shown first.
- New versions are published as a zip with only the finished program - no source code.

## 2.12.0
- Crown Matcher now learns from the training data. A ranking model trained on every answered crown so far (399 crowns from 9 batches) chooses between each crown's closest candidates, using everything measured about them - outline difference, signature fit, boundary distance, overlap, size agreement, how likely the resting position is, the crown's height, cases with several crowns. Judged fairly (each batch by a model trained only on the other batches) it puts the right case first for 64-65 % of crowns instead of 62 %, and no batch did worse. It is retrained as new training batches come in.
- Safety: the learned ranking only changes which case is shown first. Where it disagrees with the outline alone, the case is shown to be checked; it never makes anything automatic that wasn't before. In the replays no crown was confirmed wrongly. On the board photo (a phone photo, unlike the training pictures) 64 crowns were matched automatically instead of 69 - the others are shown to be checked.
- Live mode: a new, rarely shown camera check 'Marker size?' - only when, after at least 8 crowns, the crowns still have to be made more than 7 % bigger or smaller. It points to measuring a cut marker.

## 2.11.1
- Live mode, the recording, the main cause: the station's size correction had been learned with the camera at another height. Replaying the recording with that old correction gave exactly the same wrong answers; with a fresh start, all five crowns were right. The size correction is now tied to the set-up it was learned with (camera height and marker size) and starts afresh when either changes.
- Smart follows the crowns within a session: when crowns keep being found in files from before its dates (in the recording they were from 22-23 Dec while Smart, correctly for a Tuesday after Christmas, picked 24 and 28 Dec), Smart now takes those days in by itself and stays Smart.
- Remove confirmed files from the list can no longer block a right match: a crown that clearly fits a file taken out earlier (a re-check, or an earlier crown that took the file by mistake) still gets it, shown as 'already matched to an earlier crown - check it'.
- No pixels per mm anywhere on screen. 'Too far' only shows when the camera is extremely far away; the 'Camera too far' check from 2.11.0 is gone (the marker already handles the distance). 'Too dark' stays.

## 2.11.0
- Live mode, the recording: no more 'no file' crowns where there is none. Bright spots on the mat (at its edge, next to the stand, the marker's border) were painted out of the empty-mat picture and then came back as crowns. After Calibrate - which checks the mat is empty - the empty mat is now taken as it is. The marker is also followed if it moves, so it's never taken for a crown, and the mat keeps 5 mm off its edge and must match the mat's colour.
- New camera checks: 'Camera too far' (fewer than 11 pixels per mm - the recording ran at 7.7, half the usual detail) and 'Too dark' (the marker's black and white come out grey: turn on the light).
- Crowns found only by the second look (files from before the chosen dates) count as less sure and need twice the lead to be confirmed. When crowns keep coming from before the dates, a message says to choose dates that include those days.
- Fixed: Start camera, Calibrate and Match crowns didn't pulse - the pulse was set up for the wrong kind of button. They now pulse clearly when they're the next step.
- Fixed: the confidence text floated over the camera picture (and over the start text); it's gone - the meter only shows with a crown under the camera.
- Every station is asked for the marker size once more (the window could be missed before); only that window marks it as done.
- Photo mode: click 'Confidence' to sort the list (high first, low first, photo order); the crown details say 'File date' and no longer show the area; no text line under the case groups; the notice is two short lines.
- A small version number bottom right. The left panel's last options always stay reachable.
- REQUIREMENTS.md (in the program folder) lists every decision so far, with the checks run before each delivery.

## 2.10.0
- Focus: Calibrate now focuses on the marker itself. It steps the camera's focus, measures how sharp the marker is at each step and keeps the sharpest - so the focus lands on the mat, not on a carpet or the room behind it, which autofocus sometimes picked. 'Lock focus and exposure' (Advanced, on) and 'Lock focus after Calibrate' are now one option. A camera whose focus can't be set keeps focusing by itself.
- Live and training mode: the work surface is now the mat the marker lies on - grown from the area around the marker (just as smooth, similar brightness) - so a carpet, a desk or a wheel around the mat is ignored instead of read as a crown.
- Live mode: a confidence meter for the crown(s) under the camera replaces the counts above Recent crowns: from red (no file, 0 %) to bright green (100 %). Every crown's confidence is kept, and training mode records it in samples.csv.
- New camera check: 'Crown on marker' when something lies on the marker (take it off, or move the marker and press Calibrate).
- 'Crowns touching' no longer shows for a bridge: only a really narrow contact between two crowns counts.
- Live mode: when several crowns in a row find no file (or only a very weak match) while the dates are Manual, a message says the dates may be why.
- Training mode records the confidence, the dates chosen, the dates Smart would pick, and the right file's date and age in workdays - to keep checking and improving Smart.
- Inches: the marker size can be typed with a fraction (1 1/2, 1 15/32); the marker window shows what it understood in inches and mm.
- No 'row' label under crowns on the camera picture or in the live answer any more.
- Advanced, reordered: units and marker first, then the tick options, camera resolution, the look, the audit folder at the bottom, and Experimental folded away in its own section (closed by default). The guide box is off by default.
- Browse buttons are greyed out until the Windows dialog has opened and closed (it can take a while on network drives), so it can't open several times. Start camera pulses until the camera runs; Match crowns pulses after taking a photo.
- Texts: no mention of a carbon fibre board; 'Answers appear on the right as soon as the crown is still' and 'It's saved in the output folder under Camera photos' are gone.

## 2.9.8
- The marker size window has its own Print markers button, for stations that don't have markers yet (print at 100 %, cut one out, measure it and enter the size), and a mm / inches switch, which sets the units for the whole program.

## 2.9.7
- First run: right after the short tour (or at the next start for stations already in use), the program asks you to measure one cut-out marker and enter its size. It can't be skipped: everything is measured from the markers, and a wrongly printed marker (for example with 'Fit to page') is the most likely reason crowns don't match.
- Photo mode: a photo taken with the camera above the mat (Take photo) is now measured with that camera's perspective. Up close, a crown standing higher looks noticeably larger than on a phone photo, which made the size look wrong and could stop every automatic match. When the size still has to be bent a lot, the notice now points to the marker size as well as the dates.
- Take photo can only be pressed once the camera picture is there and has had a moment to settle (Calibrate in the camera window too).
- Match crowns pulses once a photo is ready, as the next step.
- The 'older copy is still running' banner is gone (it could show when no older copy was running; the program closes an older copy by itself when it starts).
- The guide under ? is rewritten: shorter, plain English, no rows, and a description of the camera check in live mode.

## 2.9.6
- Live and training mode: with the camera focusing by itself, a hand in the picture can pull the focus. A still picture is now only matched once the focus is back (judged on the marker, which is always in view and always sharp-edged); the program waits up to 3 seconds and shows 'Focusing' meanwhile, so a crown is never read from a soft picture.
- STL file names from other sites are read correctly: units in brackets ('A2 (2) 1933913'), the shade after other words ('ML A2 (1) 1934858' is shade A2) and shades with a prefix ('ZA2'); words like RUSH and endings like '_29_0' were already fine. Crowns of one case were always kept apart by their files; now their unit numbers are right too.
- The 'Crown detail' warning now only appears when crowns are too dark. In the 24 and 28 Dec batches, bright (washed-out) crowns were right first more often (81 %) than crowns lit to show surface detail (66 %) - the clean outline matters more than surface detail for now.
- Wording: Calibrate now says it needs an empty mat.

## 2.9.5
- Fixed: photo mode stopped with 'ValueError: max() iterable argument is empty'. On a patterned surface (the wooden desk in Georgia: 132 objects found for 6 crowns) the sprue check could take away all of a small speck, leaving an empty outline. A sprue stub is now never more than a small part of an outline, and an empty outline is simply left out.
- Photo mode: when far more objects than STL files are found, the notice says the background has a pattern (wood grain, print, scratches) and to lay the crowns on the black mat or the carbon fibre board with the four markers on it.
- Camera focus: by default the camera now keeps focusing by itself and only exposure and white balance are locked - some cameras jumped out of focus the moment their focus was locked. 'Lock focus after Calibrate' under Advanced (off) brings the lock back for cameras whose focus wanders.
- Calibrate refuses while crowns lie on the mat and says so ('Take the crowns out of view first ... it needs an empty mat'); its tooltip and the live tour say it too.
- STL folders: there's no default folder any more - the box is empty until one is chosen, then remembered. Day folders named without a year (like '12.28') are recognised, so only the days in range are opened (e.g. P:\_Milling\_Dry Mill\12.28\_Crowns\...). STL files without a case number (jaw scans, models) are left out with one summary line instead of a line each.

## 2.9.4
- Training mode: the turn-over and side prompts now use the program's gold on its dark panels, with a slow glow and the turning arrow, instead of bright blue - still impossible to miss, also as a banner on the camera picture.

## 2.9.3
- Starting the program no longer shows a photo or starts reading STL files: the photo box starts empty, and STL files are read only when you press Match crowns or Start camera (or change the dates while the camera runs).
- A short first-run tour for each mode: up to three spotlights (photo mode: the photo, the STL folder, the guide under ?; live mode: the camera, Calibrate, the guide; training mode: the answer buttons, the training folder, the guide). Skip ends it, it only shows once per mode, and 'Quick tour' under ? shows it again.
- Training mode: the prompts to turn a crown over or lay it on its side are bright blue with a turning arrow, and also appear as a banner on the camera picture.
- Training mode, cases with several crowns: once a crown is done the screen says 'This crown is done - take it out of view and put the next crown of case 1931270 under the camera.' Recent crowns shows 1/3, 2/3 ... for them, as in live mode.
- Training mode: the other side is also compared with the second look's files (the days before the dates), as the first side already was.
- From the 24 Dec redo run: the overflow error is gone (every answer has its line). Of the crowns whose file was in the dates, 10 of 11 were right first; found by the second look, 6 of 8; 4 crowns had files from even earlier, which no dates covered.

## 2.9.2
- Training mode: for a case with several crowns the instruction now reads 'This case has 3 crowns, put one crown at a time on the screen.'

## 2.9.1
- Fixed: 'argument 1: OverflowError: int too long to convert' in training mode. A crown found by the second look (from the days before the dates), or a typed case outside the dates, started a look-up of its STL files by name, and that Windows file search was handed 64-bit numbers it couldn't take. The search is fixed, falls back to a plain search if Windows refuses, and crowns from the second look no longer need a look-up at all.
- Training mode: the next step shows the moment you answer (saving, copying the STL files and writing samples.csv carry on in the background). One message at a time: 'Saved - now turn this crown over', then 'Done - take it away and place the next crown' once the other side is saved. CORRECT and INCORRECT only show when they can be used. The Row line is gone.
- Training mode: the other side (or side shot) is saved once the crown has been moved and looked at again - also when it was put down somewhere else or looks much the same - so the prompt no longer sticks. Taking the crown away instead cancels the extra picture. Side shots now come every 4th crown instead of at random.
- Training mode: cases with several crowns show 'This case has 3 crowns (1 of 3 seen): answer for each crown on its own, one at a time', and with more than one crown on the mat it asks to take the others away.
- Training mode: the empty surface is saved again only after 10 minutes or a new Calibrate (the last batch had 17 whole pictures of it).
- Live and training mode: the guide is now a box in the middle of the camera picture ('Guide box' under Advanced) - place crowns inside it. The training folder's Browse is the folder icon.
- From the 24 Dec batch (174 files in the dates): 26 of 28 crowns right first, and 23 of 24 right on their other side.

## 2.9.0
- Training mode saves a crop around each crown at the camera's full resolution (the crown plus 12 mm around it, no extra compression) instead of the whole picture, plus each learned empty surface once, so the crop can be put back in place. A picture is roughly a twentieth of the size, so one 500 MB upload holds far more crowns.
- Training mode, optional 'Both sides' (on): after each answer, turn the crown over; the other side is saved with the same answer, together with the program's own first answer for that side. 'Side shots' (on): now and then (1 in 5) it also asks to lay the crown on its side. Skip (Esc) leaves out the extra picture; taking the crown away does too.
- Training mode records the program's 10 closest files for every picture, which side it was, and where the crop sits in the full picture.
- Remove confirmed files from the list is now on by default, with a delay: a crown's file only leaves the list once two new crowns have turned out to be other crowns. A crown put back to re-check is still recognised, and putting it back starts the count again. It stays in force when the dates change (Smart or Manual) and the second look never brings a removed file back. Training mode never removes files, so its answers don't depend on earlier crowns.

## 2.8.0
- Live and training mode compare outlines at 0.05 mm (was 0.1 mm): crowns are measured and the STL outlines drawn at that resolution, using the detail the camera already captures. On all training data together: 226 of 333 crowns right first instead of 223, 94 matched automatically instead of 91, no crown confirmed wrongly either way. It adds about a tenth of a second per crown.
- Photo mode stays at 0.1 mm: a phone photo of the whole board holds no finer detail, and in the test 0.05 mm gained nothing there. Each STL file is now drawn at both resolutions when it's prepared, so photo mode works exactly as before.
- After updating, every STL file is prepared once more (about 0.9 s per file instead of 0.55 s, once - it's remembered after that).

## 2.7.1
- Live and training mode: guide lines over the camera picture - thin black lines dividing it into thirds, as on a professional camera - to place crowns in the middle square, where the picture is most accurate. 'Guide lines' under Advanced (on by default).
- The reference piece option has been removed again (it can't be milled on the crown mills, and it would only have helped the first few crowns of a session).
- Fixed: 'Crowns touching' could show for a bridge without a file; it now only shows for a narrow contact between two crowns, not for a bridge's connector.

## 2.7.0
- Finer outline comparison: outlines are now compared at 0.1 mm instead of 0.2 mm, in every mode. On the board photo 69 crowns were matched automatically instead of 57 (the known crowns still right); on the second training set 38 instead of 33; no crown confirmed wrongly anywhere. It costs about a second per board photo and nothing noticeable in live mode, so there's no option to switch it off.
- Shade matching (experimental, off by default), now for every mode and rebuilt around a live baseline: each shade's colour is learned from the crowns matched with 90 % confidence or more in this session or on this board, relative to the marker's white, and only used as a tie-breaker once two sure crowns of a shade have been seen. Nothing is kept between sessions, so a different camera, lamp or location simply builds its own baseline. With diffuse light, yellowness told A2 and A3 clearly apart; the overall effect is still small and mixed, so it stays off by default.
- Reference piece (Advanced, off by default): a small lopsided tablet (24 x 14 x 4 mm) whose STL is saved with Print markers, to mill once per station. When the option is on, live and training mode match nothing until Calibrate has found the piece on the mat, then use its exact size (it can be left lying there); in photo mode the piece must be on the board. In tests the size was recovered to within 0.1 %.

## 2.6.1
- Photo mode: Smart now picks the dates for the day the photo was taken (from the photo's own date), not for today - a photo from 17 Dec gets 15-16 Dec. Live and training mode keep going by today.
- Photo mode: when the crowns clearly don't fit the chosen dates (more than 1 in 5 without a file, or the size bent by more than 6 %), nothing is accepted automatically and the notice says so, with the dates Smart picks for the photo. On the board photo matched against the wrong days, 28 crowns had been accepted wrongly; now none.
- Confidence: crowns show how likely their match is right, in %, worked out from all training answers so far (instead of the outline difference). The crown list shows only the case and its confidence; the crown details show the case, the file, the day it was saved and the confidence, plus the two next most likely cases.
- No more confirming by hand: the Confirm button in live mode and the Confirm / Use / Accept suggestion / No match buttons and their shortcut keys in photo mode are gone.
- Photo mode notice: shorter - 'Missing crowns' with the files under 'Show the files', and cases missing a crown under 'Show the files'. Clicking Matched / To review / No match at the top spotlights those crowns; clicking again shows all.
- Smart learning starts after 4 very sure automatic matches (90 % confidence or more) instead of 25 crowns.
- 'Remove confirmed files from the list' is a live-mode option only; shorter descriptions for it and for 'Skip holidays'.
- Equal-width buttons: Smart / Manual span the dates, Units and Scale span the column, the three looks share the column. The note about wider dates sits under Smart / Manual and reads 'With this date selection accuracy drops to X% compared to Y%'.
- The audit folder's Browse is the folder icon; 'Scale corrected by' is no longer shown; the spotlight is gentler; the picture check pulses green when everything is Good.
- Fixed: a newly chosen photo now starts fitted and centred and can be dragged before matching.
- Training pictures stay at full quality (no extra compression), so fine surface detail is kept.

## 2.6.0
- Smart dates: the 'Usual dates' button is replaced by Smart (on by default) and Manual. Smart picks the dates by itself: yesterday's workday and the one before, adjusted over time to how old the files of the surely matched crowns usually are (after 25 crowns, never fewer than 2 or more than 6 workdays). Changing the dates by hand switches to Manual; pressing Smart goes back. Learning only counts the crowns' file dates - nothing extra is searched or read.
- Second look: a crown without a clear match in the chosen dates is also compared with the files of the 3 workdays before (no further). Those files are prepared in the background after the chosen dates, so nothing waits for them; a file from there is only taken if it fits clearly better, and the chosen dates stay as they were. In tests, crowns whose files were moved to the earlier days were found again (and marked as found by the second look); look-alikes stay to be checked.
- Holidays: Smart skips the days a US lab is normally closed (New Year, Memorial Day, Independence Day, Labor Day, Thanksgiving and the day after, Christmas); 'Skip holidays' under Advanced switches this off.
- Wider dates: when more workdays are chosen than Smart would, a note under the dates says roughly how much less often the right case comes first (e.g. '6 workdays, about 330 files: roughly 68% right first instead of 84%'). Worked out instantly from what the program already knows - no files are read.
- STL folders with one folder per day (as other labs keep them): choose the main folder; folders named after a date are only opened when their date is in range, others are judged by their date as before.
- Live mode: new picture checks 'Crowns touching', 'Dirty mat' (only for a really dirty mat) and 'Camera moved' (the marker more than 6 mm from where it was at Calibrate).
- Bridges: never accepted automatically with an outline difference above 0.30, in any mode (a bridge whose file was missing had matched another bridge at 0.33 on the board photo).
- Nesting reports (experimental, off by default): the reports folder is always shown, small, under the option.
- Fixed: in training mode, restarting the camera while an answer was still being saved could mark the new session's first crown as already answered (the likely cause of the crown that couldn't be confirmed after a camera restart).

## 2.5.10
- Live mode: the picture check now shows every problem that applies at once (up to three, most serious first), each its own clickable word - for example 'Crown detail' and 'Crown at edge' together.
- Live mode: new picture checks - 'Uneven light' (one part of the mat much brighter than another), 'Harsh light' (shiny spots washing out the crowns, or hard dark shadows next to them) and 'Crown at edge' (a crown at the very edge of the view, seen at an angle). They're lenient: your current set-ups don't trigger them.
- Training mode: 'How sure the program is' also shows how sure it is per position - right side up, upside down and lying on its side - and, only when the dates are wider than usual, an estimate for that many files. samples.csv records each crown's position and whether the dates were wider than usual.
- Fixed: a crown lying at the very edge of the picture could stop the empty surface from being learned.
- 'How sure the program is' includes the 23 December afternoon batch.

## 2.5.9
- Fixed: after restarting the camera during a training session, a crown could show as already saved and CORRECT / INCORRECT stayed greyed out (crown numbers start again with each camera start; answers are now kept per camera session).
- From the large no-file batch (103 crowns without an STL file): the program never confirmed a single crown without a file automatically, but four bridges without a file would have been. A bridge judged alone now needs an outline difference of 0.22 or less before it's confirmed automatically; every right bridge so far stayed under 0.21. 'How sure the program is' now includes that batch.
- Live mode: when a crown is orange, a clear prompt appears on the picture itself: turn this crown upside down for a better match.
- Live mode says that only one marker is needed (photo mode needs four); the marker sheet, the Print markers button and its message say to cut along the dashed line, keeping the white border.
- Recent crowns (live and training mode) shows the last three crowns, with no scroll bar; the small grey texts in the training panel are gone; 'size fitted' is no longer shown under the camera.
- Simpler screens: no explanation text under Photo, Browse for the photo is an icon, 'Settings' instead of 'Camera settings', 'Usual dates' explains itself on hover (including that fewer days give more accurate results), no 'Good to know' in the help.
- Advanced: the background choice is gone (recognised automatically), Scale reads 'Automatic', shorter descriptions, and the experimental options - shade matching, nesting reports and crown anatomy - are together at the bottom.

## 2.5.8
- Training mode: when the program rightly says "No file", CORRECT can now be pressed (it was greyed out); the picture is saved as a crown without an STL file.
- Training mode: every training session gets its own folder, named with the date and the time of its first answer (e.g. "Crown Matcher training 2026-12-23 1432"), so several sessions on one day no longer share a folder. A folder is only made once an answer is actually saved; opening Training without answering leaves nothing behind. The 500 MB warning counts the current session's folder.

## 2.5.7
- Fixed: live mode showed a second Camera and STL files section (a copy left behind by an edit in 2.5.6).
- Training mode: a Recent crowns list like in live mode, showing which crowns were saved.
- Training mode: for a crown without an STL file, type "No file" (any capitals) where you'd type the right case number; a small note under the box says so.
- Training mode: fixed the CORRECT / INCORRECT buttons being replaced by SAVE / CANCEL without explanation. The correction box now says which crown it is for, closes by itself if that crown is taken away, and shows any problem in place. If samples.csv is open in Excel, saving carries on in a second file instead of failing.
- Training mode: shows the size of today's training folder and warns when it gets close to the 500 MB upload limit; pictures are saved a little smaller.
- All modes: a possible sprue leftover (a small knob on a neck at the edge of the outline) is recognised, and the crown is then compared both with and without it, using whichever fits each file better - so a real stub doesn't spoil the match and a feature mistaken for one costs nothing. On all training data so far the results are unchanged.
- Crown anatomy: a first comparison of each candidate's surface with the crown's shading was built and tested on the new, better-lit batch. It isn't yet reliable enough (in close calls it picked the right case 7 times out of 26, against 19 for the outline), so it isn't used yet.
- Training mode: 'How sure the program is' includes the 23 December batch (57 answers, 48 right first; everyday crowns 24 of 24).

## 2.5.6
- Nesting reports (experimental) no longer ask anything and leave nothing out: once a couple of crowns are surely matched, the files milled together with them get a small advantage over look-alikes from elsewhere. Files missing from the reports are never put at a disadvantage, so a report that failed to export does no harm. On the training pictures of crowns in the sample reports, one more crown was confirmed automatically (9 instead of 8, none wrongly); the board photo is unchanged.
- The choice that limited the candidates has been removed, and the settings file's location is no longer shown.
- Calibrate: the camera no longer snaps out of focus after finding it. The focus it found is now kept when autofocus is switched off (many drivers jump back to an old focus position at that moment); if a camera still loses sharpness, its autofocus is simply left on.

## 2.5.0
- Nesting reports (still experimental): read for photo, live and training mode alike; only PDFs are read, in every subfolder (.nc files are ignored); reports from any nesting software that list the STL file names work.
- 'Remove confirmed files from the list' is back under Advanced for every mode, off by default: a confirmed file isn't offered again this session (live mode: when the crown is taken away; photo mode: for the next photos).
- Your choices are remembered, now including the look (dark or light).
- Live mode: new picture warning 'Crown detail' when the crowns show no surface detail: washed out, too dark, or lit so evenly that cusps and fissures cast no shading.
- 'Include crown anatomy' under Advanced (on by default): the groundwork for comparing cusps, fissures and the cavity with the STL file. It has no effect yet: the pictures so far show no surface detail to compare.

## 2.4.0
- One matching logic for every mode: photo mode, live mode and training mode now share the same size model, size fit, scoring and decision rules (one set of functions), so any improvement reaches all three. Live and training mode already ran the same code; photo mode had its own older version of the size and decision steps.
- Photo mode gains from that: the size now allows for how high each crown stands above the markers, and is fitted to the crowns on the board. On the board photo: 57 crowns matched automatically instead of 40, the known crowns still right and none confirmed wrongly.
- From the second training-mode batch: both crowns the program missed (1928819 and a bridge, 1930449) were lying in less usual positions that it didn't consider. It now also tries resting positions down to 0.5 % likely (up to 14 per file). Replaying the training data: second batch 19 of 19 right (was 17), first batch 51 of 61 (was 50), the second training set 93 of 166 (was 88), still with no crown confirmed wrongly. The outlines are prepared once more after updating.
- Every Browse button now opens the Windows dialog; the program's own folder window is gone.
- Training mode: 'How sure the program is' includes the second batch.

## 2.3.0
- Training mode: a correction now always shows on screen. When the right case's STL files weren't in the chosen dates, the program kept showing its wrong answer (also after a restart) - that is what happened with 1929193 (shown as 1930248) and 1929461 (shown as 1930448). It now looks the case up by name in the STL folders, also outside the dates, uses those files from then on (the next picture of that crown was then recognised) and copies them to the training folder; if no file exists, it says so.
- Training mode: samples.csv also records whether the right case was in the chosen dates, where it ranked among the program's suggestions, the five closest cases and how many files were in the dates; the file of the case the program mistook it for is copied too. This makes each batch far more useful for improving the program.
- From the first training-mode batch (61 answers; 44 right, and 44 of 52 when the right file was in the dates): the size fitted to the crowns can no longer jump far in one go. In that session it once jumped from 0.94 to 1.25 for two crowns, which were then both wrong.
- Training mode: 'How sure the program is' now also includes that batch (everyday crowns 82%, bridges 97%, look-alikes 29%, crowns without a file in the dates 11%).
- Live mode: new picture warning 'Cut markers' when markers are still on the print sheet (several markers in view, or white paper reaching well beyond the marker's own border).
- Print markers: the sheet, the button's tooltip and the message now say that photo mode needs all four markers and live mode needs only one, cut out.
- No sideways scroll bar any more: long messages and paths wrap, buttons shrink to fit ('Take photo…'), and the side panels can never scroll sideways.

## 2.2.0
- Camera: settings (focus, exposure) are now only changed between two pictures, on the thread that reads them - changing them from another thread at start-up could make the camera crash or disconnect.
- STL preparation could hang on its last file after the dates were changed: the helper processes are now kept for the program's whole life instead of being restarted, and a file that can't be read within a minute is skipped (and named in the Audit) instead of waiting for ever.
- Live mode: one Calibrate button does everything (focus, lock focus and exposure, read the marker, learn the empty surface); it pulses after the camera starts until it's pressed. Photo mode gets a Calibrate button too (focus, lock, check the four markers).
- Photo mode: a new photo (chosen, dropped or taken with the camera) shows straight away; Match crowns then adds the outlines.
- Browse for the photo and for STL folders uses the Windows dialog, now opened inside the program so it's instant.
- 'Zoom to the selection' is off again (it had been left on by an earlier setting).
- Cases with several crowns: crowns of one case are told apart by their own files - a crown is never counted twice, and a second crown of a case is given the other unit's file when it fits about as well.
- Small and narrow crowns (front teeth) need a clearer lead and a closer fit before they're accepted automatically, in both modes.
- The photo-mode notice no longer shows up in live mode; it has a clear border above it. Live mode has its own notice for crowns without a file and cases missing a crown.
- The Activity panel is called Audit.
- Live mode: choosing another camera stops the running one and starts the chosen one straight away.
- Training mode (? → Training): the live picture, the program's answer in very large print and two large buttons under the picture, CORRECT (Enter) on the left and INCORRECT (Backspace) on the right, where the right case is scanned or typed. Each answer saves the picture, the right case's STL files and a line in samples.csv to the 'Training folder output' you choose, to send in for improving the program; the program itself keeps no database. A compact overview shows how sure the program is per kind of crown, in %, least sure first.

## 2.1.0
- Live mode copes with changes to the camera set-up (mat raised or lowered, camera moved): the size is now also fitted to the crowns themselves. After about four crowns the program uses the size at which the session's crowns fit their files best, and keeps adjusting it. With the marker at your 35 mm setting, the second training set now settles at the right size within six crowns.
- Live mode: bridges seen from one side need a clearer lead before they're confirmed automatically (a bridge without a file had slipped through).
- Photo mode: 'Spotlight the selection' under Advanced switches the blur-and-darken highlight on or off (on by default).

## 2.0.0
- Always starts in Dark mode.
- Cases with several crowns (e.g. A1 1 1929662 and A1 2 1929662): the program counts them and warns when not all crowns of a case are found, in photo mode and in live mode.
- Photo mode: everything except the selected crowns and their immediate surroundings is blurred and darkened.
- Live mode, from the second training set: crowns already lying on the surface are now found (176 of 180 pictures instead of 64); the size correction now depends on how high each crown's outline sits above the surface, which helps a close camera.
- Live mode: the manual focus slider is gone; the camera auto-focuses and locks when it starts ('Auto-focus, then lock' stays).
- The output folder is now the Audit Trail Output Folder: it only receives a daily text file with everything shown under Audit, plus every decision. No other files are written there; camera photos are kept with the program's own data.
- The progress area under Match crowns / Start camera is larger and animated, and also shows STL preparation and camera start-up.
- STL check: when the dates or folders change, the previous check stops at once instead of running on alongside (the cause of it seeming stuck). A warning appears when the dates span more than three workdays or more than ~450 files.
- Help: shorter guide, 'Created by David de Jong', and this changelog.

## 1.9.0
- Camera start rebuilt: settings applied after the first picture, DirectShow first and Windows Media Foundation second, gives up after a minute with a message.
- The camera list never opens cameras (that could reset them); a refresh button next to it.
- Take photo with the camera: choose the camera, wait for its picture, no broken image.
- Phantom 'no file' outlines from the camera re-adjusting brightness or colour are gone.
- The picture indicator watches the marker ('Marker', 'Recalibrate') and lighting, and pulses when there's a problem.
- Starts in photo mode; browser-tab icon from the Catalis mark.

## 1.8.0
- 'Pan-Am Dental Lab' spelling.
- Scanner: a scan works wherever the cursor is (another field keeps its value).
- Live mode: cameras by name, background camera start, 'Remove confirmed files from the list' (off by default), Clear button, automatic tidying of overlapping outlines, one Calibrate button, picture indicator.
- Camera resolution, focus lock and sensitivity moved to Advanced.
- Photo mode: Take photo with the camera; overview and case groups at the top, the no-match notice at the bottom.

## 1.7.0
- Live mode rebuilt from the first training photos: empty-surface model, work surface found automatically, several crowns at once, turn-over combining both sides, size correction learned per station, focus controls.
- Skip and Ctrl+Z undo; the search bar hidden in live mode.
- Date range (from-to) with 'Usual dates', and a note when crowns have no file and the dates may be the reason.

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
- Windows program built with PyInstaller.
- Oqcam API replaced by reading nesting-report PDFs (now an experimental option); shade matching made experimental; one STL folder with a day selection; crowns may lie any way up.
- Dark interface in the Catalis style, bold text, Catalis logo.
