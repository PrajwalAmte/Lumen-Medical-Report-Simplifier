---
name: lumen-report-reader
description: Read and explain medical lab reports (blood, urine, lipid, thyroid, liver, kidney panels), prescriptions, and imaging or ECG reports from a PDF or photo, including handwritten pages. Extracts validated values with reference ranges and high/low flags, tracks results over time, and runs entirely on the user's computer. Use when the user shares a health report or asks what their test results mean.
license: MIT
---

# Lumen: private lab report reader

Lumen turns a lab report (PDF, JPG or PNG) into validated facts: each test's value, unit, reference range and high/low status. You then explain them in plain language. Everything runs on the user's computer. Lumen makes no network or AI calls, and nothing is uploaded.

It is not a doctor. It never diagnoses, and neither should you.

## Requirements

- Python 3.10 or newer
- Tesseract OCR: `brew install tesseract` (macOS) or `sudo apt install tesseract-ocr` (Ubuntu)
- poppler: `brew install poppler` (macOS) or `sudo apt install poppler-utils` (Ubuntu)

The first run creates a private Python environment inside this skill's folder and installs a few packages (about 1 minute, needs internet once). If something is missing, the script prints `{"error": "..."}` with the exact install command. Relay it to the user.

Every command below is run as `scripts/lumen <command>` from this skill's folder (use its full path) and prints one compact JSON object.

## Reading a report

1. Run `scripts/lumen analyze "<path>"`. Add `--explain` only if the user wants the meaning, causes and doctor questions for abnormal values; otherwise explain from your own knowledge, which costs far fewer tokens.
2. Explain the result:
   - Start with `abnormal_values`: value, range, direction (high or low) and severity, in plain language.
   - Summarize `normal_values` briefly, with no need to list each one.
   - Use values, units, ranges and directions exactly as given. Never recompute, round or reinterpret them.
   - Tell the user to check every item in `warnings` and `check` against the original report.
   - A range marked "(typical)" is a typical adult range because the lab's own was unreadable. Say so.
   - Medicines found are only a list of what is on the page, not advice.
3. If `narrative` is present (ultrasound, X-ray, ECG), explain the findings and the impression term by term. Do not add findings that are not in the text.
4. End with questions to ask their doctor, and say to seek prompt medical care if anything looks urgent.

## Handwriting, photos and faint scans

If the result has `unread_pages`, OCR found no values on those pages (handwriting, a stamp, a phone photo of a screen). Read them yourself:

1. Run `scripts/lumen pages "<path>" --pages 2 3`. It writes JPEGs and prints their paths. Open each image file to look at it.
2. Transcribe each lab result, one per line, exactly as written: `Haemoglobin 10.8 g/dL 12.0 - 15.5`.
3. Pipe it through validation: `scripts/lumen text --from-image <<'EOF' ... EOF`. Lumen checks units, plausibility and ranges, and marks these values as read from an image.
4. Never guess an unclear digit. Leave that line out and tell the user. A wrong number is worse than a missing one.
5. Tell the user to confirm anything handwritten, then delete the temporary image files.

Handwritten items Lumen has no test for (blood pressure, weight, prescription notes) you can explain straight from the image, with the same no-diagnosis rule.

## Pasted text

`scripts/lumen text` reads report text from stdin, one result per line. Use it when the user pastes values.

## Tracking results over time (opt-in)

History is off until the user agrees. Before saving, tell them it stores test values, units, ranges and the report date on this computer only (in `~/.lumen`). It never stores their name, ID numbers, file path or report text. Then:

- `scripts/lumen save --path "<path>" [--label "annual checkup"]` saves a report. If it says the date isn't printed, ask the user for it and pass `--date YYYY-MM-DD`. For text you transcribed, use `--stdin --from-image`. Saving the same report again changes nothing. Unreliable values are not saved.
- `scripts/lumen reports` lists what is saved.
- `scripts/lumen history "HbA1c"` shows one test across reports, with the trend (rising, falling or stable), change, and how often it was out of range.
- `scripts/lumen overview` shows what changed since the previous report: biggest changes, newly abnormal tests, tests back in range.
- `scripts/lumen delete --id 3` or `scripts/lumen delete --all` removes saved data. This cannot be undone, so confirm first.

Reference ranges can differ between labs, so judge each result against its own printed range. Dates are read day-first (12/03/2025 is 12 March), as is usual in India.

## Other commands

- `scripts/lumen lookup "SGPT"` gives a test's meaning, typical ranges and common causes (it accepts abbreviations).
- `scripts/lumen tests [--category lipid]` lists the 120+ tests Lumen recognises.

## Limits to be honest about

- Reference ranges for typical adults are fallbacks. The lab's own range wins.
- Scanned and photographed reports can be misread. Digital PDFs are the most reliable.
- Lumen recognises common tests (CBC, lipid, thyroid, liver, kidney, diabetes, vitamins, urine and more) but not every test a lab can run. Unrecognised lines are simply not listed.
- It is built around Indian lab report layouts and units; other layouts usually work but are less tested.
- It does not replace professional medical advice.

Source and documentation: https://github.com/PrajwalAmte/Lumen-Medical-Report-Simplifier
