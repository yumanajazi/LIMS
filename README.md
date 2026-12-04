# Micro-Auto LIMS — Phase 2

Made for RSH Wellness. Flask + SQLite, one folder, runs on a lab PC.

## Start (PowerShell, inside this folder)
```
pip install -r requirements.txt
$env:MICRO_DATA="data_demo"      # practice.  Use "data_real" for real work
python manage.py init --demo     # demo only.  Real: python manage.py init
python manage.py run             # http://localhost:5000
python tests/test_app.py         # 84 checks
python tests/test_phase2.py      # 28 checks
```
Upgrading: stop the old program, keep a copy of the old folder, then copy your data folders (data_demo / data_real) into this one.
An old demo folder still has `analyst2`: disable it under Admin -> Users.

## Sample flow (SOP 13)
Unit requests (single, or Excel upload) -> **Microbiologist only** accepts (many rows, one signature) -> **Analyst only** records results -> Microbiologist reviews.

## Logbook flow
Entry (analyst or micro) -> Checked by a second person (micro or QC manager). Only checked entries can be linked.

## Traceability chain
- Media receipt -> Media preparation (+ autoclave cycle) -> Sterility check / GPT -> used in water analysis, sub-culturing, monitoring, MLT
- Strain receipt -> Sub-culturing -> Culture suspension -> GPT
- Water sampling -> Water analysis
- Disinfectant preparation -> Lab cleaning;  Fumigant preparation -> Fumigation;  pH calibration -> pH usage
Links are chosen by the person; only the main ones are compulsory.

## Confirm with QA before real use
- Annexure document numbers that disagree inside your files: 005/ANX001 shows 002; 007 and 011 omit "-M"; 025 shows 024; 029 ANX001 shows 030. The program uses the SOP number.
- Water A.R. number is typed by hand (format not given). Unit-03 sample prefix `MU-W` is still a placeholder.
- Limits applied: temperature NMT 25 C, RH 40-60 %, balance and pH ranges from the annexures, GPT recovery 50-200 %, water NMT 100 (purified) / 500 (raw), TBC NMT 100, TYMC NMT 10, environmental monitoring against the action limit entered.
- Column lists were simplified from the annexures: compare each logbook with its sheet.
- Pathogens are optional: the program does not force the right set per sample type.

## Not included
SOP 18, 27, 30, 31, 32, Preservative Efficacy Test (no SOP files supplied) · labels · SOP 14 swab results · detailed identification-test pages · COA generator · chat · document request/approval · reject step.
This is not a validated system. Run it in parallel with paper until QA has tested and approved it.

## Old paper records
Open a form -> **Paper records** -> download the sheet, type the rows, upload. A second person verifies them against the paper.
They stay labelled as transcribed, with names as written and the real entry date. They do not appear as signed electronic records.
Keep the paper originals. The document number shown is the current one: note the revision used at the time in the paper reference.

## Observation counts and chat (trial)
Observation counts: QC Manager and Microbiologist only. Readings are permanent; re-test / re-sample needs a reason.
A reading above limit must be explained before the final result is signed. Confirm with QA how this fits your OOS SOP.
Chat: admin, QC or micro create a group; only its creator adds people or deletes it. Files up to 2 MB. Page does not auto-refresh.
Chat is not a quality record and is not included in backups.

## Alerts, chat, COA
Bell = steps waiting for your signature plus unread chat messages (refreshes every 30 s).
Chat refreshes every 5 s; automatic refreshes do not keep you logged in, so 30 idle minutes still logs out.
COA (Unit-01 and Unit-02 users see only their own; QC, Micro, Admin see both): connect in the developer screen -> COA application link.
The COA application must offer (header "Authorization: Bearer <key>"):
  GET <address>/coas?unit=UNIT01  (and UNIT02) -> [{"id","unit","ar_no","product","batch_no","date","status"}]
  GET <address>/coas/<id>/pdf     -> PDF
It should send released COAs only. Use https if it is on another machine. The key is stored in the database and so is inside backups.
Practice: python tools/mock_coa.py, address http://127.0.0.1:5055, key practice-key (made-up data; use only in data_demo).
Tests: also run  python tests/test_ui.py
