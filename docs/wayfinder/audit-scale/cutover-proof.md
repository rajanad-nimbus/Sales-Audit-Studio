# Cutover proof: "current" vs "jobs"

Written before the comparison ran (ticket: Cutover: proof, then "jobs" becomes the default).

## Intended differences

1. **Days closed outside yesterday and today are audited.** "current" reconciles only yesterday and today in its sweep; "jobs" audits every closed day. The comparison therefore uses days inside that window, plus one explicit check that an older closed day is audited only under "jobs".
2. **Audits are per store-day.** "current" reconciles a business date for all closed stores in one run; "jobs" reconciles one store-day per job. Findings must be identical; run grouping and timing are not compared.
3. **Timing.** "jobs" settles and audits when work arrives (event, cutoff, sweep); "current" waits for the next in-process sweep. Only the end state is compared.
4. **Batch outcome.** A batch stays Running until its store-days finish, then ends Succeeded or Partial.

Nothing else may differ. Compared per store-day: status; cases (type, status); exceptions (type, status, amount).

## Loop ownership

- "jobs": the web process's store-day sweep does nothing; workers claim and run jobs.
- "current": workers claim nothing; the web process's sweep runs.

## Rollback

Set `audit_pipeline` to "current". Pending jobs stay in the table and are ignored; flipping back to "jobs" resumes them.

## Result

See `backend/apps/jobs/tests/test_pipeline_parity.py`.
