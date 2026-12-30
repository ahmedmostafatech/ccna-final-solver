# CCNA Final Exam Solver

**CCNA 2 SRWE • Final Exam Edition** · v1.0.0 · Windows x64

A dark-mode desktop helper for the Switching, Routing, and Wireless Essentials v7.0 course final. It matches the active question against a local bank, records uncertain items for review, and stops at the Submit Page. Use it only where your course permits automation and check every choice yourself.

## Start with the release ZIP

1. Download `CCNA-Final-Exam-Solver-v1.0.0-win64.zip`. In File Explorer, select **Extract All** into a writable folder. Run **CCNA Final Exam Solver.exe** there. Keep `_internal` and `solver` next to the app. Python is included.
2. **1 · Setup** → **Verify Setup** checks the bundled solver and question bank offline. The dashboard should show **172 questions loaded**.
3. **2 · Open Chrome (9222)** starts a separate Chrome profile. Sign in to NetAcad yourself, open the **SRWE Course Final Exam** and wait for the question and navigation buttons to load. Keep only one eligible exam open.
4. **3 · Start Solver** starts on the active question. The bar shows the number processed in this run against the live exam total. **Stop Solver** or closing the window requests cancellation. Leave Chrome on the same question while a step is in progress.
5. **Open unmatched.json** lists items to revisit. Review them, then check all selections in Chrome. Only you can confirm and submit the final exam.

The app needs Windows 10/11 x64, an installed Google Chrome browser and access to the intended assessment. The offline checks do not require Chrome or a login.

## What is in the bank

The [published SRWE v7.0 source](https://itexamanswers.net/ccna-2-v7-0-final-exam-answers-full-switching-routing-and-wireless-essentials.html) contains **172 numbered records** and **168 distinct normalized prompts**. Its numbering jumps from 21 to 23 and from 136 to 138. The bank keeps these numbers and all published variants, including seven cases for question 122 and two for question 131.

| Format | Records |
| --- | ---: |
| Single-select | 133 |
| Multi-select | 31 |
| Matching or ordering | 8 |
| **Total** | **172** |

Of the multi-select items, 19 require two answers and 12 require three. **49 records** have an image or exhibit, including all 8 matching items and 40 explicit exhibit prompts. These counts overlap. There are no PT Activity prompts in this source version. **All 172 records have usable automatic keys:** 164 multiple-choice items and 8 matching items, with 35 primary pairs and 11 matching maps including alternate layouts.

Exhibit/image questions are matched through **prompt text plus the visible option texts**; the app does not read image pixels. Candidate ranking combines prompt similarity, stored-choice overlap and answer overlap, including duplicate or generic “Refer to the exhibit” captions. Reordered options are supported. A complete, confident answer is required before any choices are selected.

Matching supports Adapt dropdowns in open shadow roots, native selects, paired buttons and recognized drag/drop controls. The solver plans the complete mapping first, supports either row orientation and repeated category targets, and verifies each assignment and the whole question before Submit. Unknown layouts, incomplete or conflicting keys, missing selectable controls and uncertain matches go to `runtime\unmatched.json`. Existing conflicting selections cause a pause.

Dropdown labels exclude hidden screen-reader counters and selection status. New combinations of published choices are supported only for an exact prompt when every visible choice has a consistent correctness flag across the stored cases and the complete result matches the requested answer count. Unknown or conflicting choices still require review. These checks measure agreement with the local bank; they do not guarantee exam accuracy for every question or format.

**Source caveat — question 93:** the publisher's five-row DHCP diagram contradicts standard DHCP roles, including a successful-lease description assigned to DHCPNAK. The bank includes a reviewed four-role DHCP key and an ACK wording variant. A complete, unambiguous four-role layout is supported; the contradictory five-row layout requires manual review. All 172 records have keys, but this does not mean every possible live layout is supported.

When available, the solver uses the exact **Skip Question** control and the current question’s **Submit** button. It waits 3–6 seconds before per-question Submit, checks selections again, and waits for the next block. If the controls or transition cannot be confirmed, it pauses. It never selects **Skip All**, checks **Yes, confirm my submission**, or clicks final **Submit**. The strict `authoring-resources` iframe guard, startup `view=` capture and active Q# block binding apply to every interaction.

Secure Course Final Exams use a shared toolbar in an open shadow root. Its Submit and Skip Question controls are accepted only when the toolbar and the active question share the same assessment container and the active Q button's block ID matches the question. The total comes from the `1 of 60 Questions` counter, including compact layouts, rather than the number of Q buttons loaded so far. Matching questions also support the visible letter badges used by the secure assessment, including resuming already verified pairs.

`runtime\results.log` records progress. `unmatched.json` covers the latest run; a previous nonempty report is preserved under `runtime\review-history` when a new run starts. The Checkpoint app, its bank and its runtime are separate.

## Terminal fallback

From the **extracted release folder**, use PowerShell to check the bundle or start the same runner after opening the exam in Chrome.

```powershell
.\solver\solve_now.exe --verify
.\solver\solve_now.exe --detect-only
.\solver\solve_now.exe
```

`--detect-only` checks the live exam binding without touching controls. Secure assessment iframes can use the generic **Common Secure Assessment | Course Final Exam** title; the SRWE course name is also checked in the parent launch tab title. The CLI accepts `--cdp-port PORT` for a dedicated Chrome instance on another loopback port. The dashboard uses port 9222.

### Open Chrome manually on port 9222

The GUI uses the dedicated profile in this command. Keep the debugging port on loopback and close that Chrome instance after use. If another browser already owns port 9222, close that debugging instance first.

```powershell
$profilePath = Join-Path $env:LOCALAPPDATA 'CCNA Final Exam Solver\Chrome'
Start-Process -FilePath 'chrome.exe' -ArgumentList @(
    '--remote-debugging-address=127.0.0.1'
    '--remote-debugging-port=9222'
    "--user-data-dir=`"$profilePath`""
    'https://www.netacad.com'
)
(Invoke-RestMethod 'http://127.0.0.1:9222/json/version').Browser
```

### Run from source

Use x64 Python 3.10 or later (tested with Python 3.12). Run in the source directory containing `gui.py` and `requirements.txt`.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe solve_now.py --verify
.\.venv\Scripts\python.exe gui.py
```

The source **Setup Environment** button installs requirements in `.venv` and runs verification. Playwright connects to installed Chrome, so this workflow needs no separate browser download. For the command-line run after opening the exam, use `.\.venv\Scripts\python.exe -u solve_now.py`. The `solver.py` entry point uses the same guarded runner.

## Rebuild and validate

```powershell
# Audit the saved bank and compare it with the cached article if available.
.\.venv\Scripts\python.exe build_answers.py --audit

# Refresh from the source, or rebuild from sources\srwe_final.html offline.
.\.venv\Scripts\python.exe build_answers.py
.\.venv\Scripts\python.exe build_answers.py --offline

# Run the matcher and tests. Browser tests use disposable headless Chrome.
.\.venv\Scripts\python.exe solve_now.py --verify
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# Build both executables, verify a fresh ZIP extraction and create a SHA-256 file.
.\build_exe.ps1

# Optional end-to-end check with local fixtures in disposable headless Chrome.
# Uses a temporary free loopback port. No sign-in or live exam is required.
.\.venv\Scripts\python.exe tests\check_packaged.py
```

The builder checks the JSON schema, source numbering, answer flags, choice counts, variants and review rules before replacing the bank. See `audits\answer_bank.json`. This version should report **172/172 prompts re-matched (100.0%)**, **171/171 reordered choice sets**, **8/8 duplicate-prompt cases**, **41/41 exhibit choice sets with an identical caption**, **11/11 matching maps**, **49/49 image/exhibit records**, and **0 missing keys / 0 schema errors**. Offline verification measures extraction and matching consistency. Browser fixtures cover selection, matching, interruption and final-page protection without contacting NetAcad. These checks cannot certify the publisher’s answer accuracy or compatibility with future changes to NetAcad.

The release files appear under `dist\`. Upload the ZIP and its adjacent `.sha256` checksum to a release. The Windows builds are unsigned.

## Troubleshooting

- **Chrome offline** — Check that the browser command returns a version. Use **Refresh Status** after Chrome starts.
- **No eligible iframe** — Keep one HTTPS NetAcad launch tab open with its `view=` parameter and the `authoring-resources` iframe. Wait for the SRWE Final Exam title and questions to load. Other exams, duplicate candidates, changed views and ambiguous active blocks cause the runner to stop.
- **Paused** — Check the log and active question. Existing conflicting choices are left in place. Complete uncertain questions manually, then resume from the desired question.
- **Missing files** — Extract the full ZIP again into a writable folder. Keep both executables and their dependencies together.
- **Sharing logs** — Keep your Chrome profile, review data, account information and browser state private.
