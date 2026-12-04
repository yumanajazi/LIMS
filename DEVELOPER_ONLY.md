# Developer access (private)
1. `python manage.py set-developer` (password 10+ characters). It prints a secret address `/x/...` once.
2. Open `http://localhost:5000/x/<secret>` -> **Correct data**.

You can: edit values (even on locked records), reopen a step, remove and restore a record, release its A.R. number,
change users, set A.R. numbers, edit or hide forms and logbooks.

Always: a reason is required, a backup is made first, and old -> new values go into the audit trail as user "developer".
Never: editing the audit trail, signatures or version history. Removed records are hidden, not erased.
To start practice data from zero, close the program and delete the `data_demo` folder only.

Tell your QA head that this access exists, and agree who approves its use.
Restore a backup: stop the program, unzip, put `micro.db` and `sigs/` into the data folder, start, verify the audit chain.
