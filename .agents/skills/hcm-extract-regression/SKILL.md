---
name: hcm-extract-regression
description: Build and run repeatable Oracle Fusion HCM Extract regression tests in TEST using synthetic workers, HDL, and assertions on the formatted payroll file. Use for Fast Formula effective-date bugs, backdated terminations, and ATTRIB_OLD change-only scenarios.
---

# HCM Extract regression tests

Use `scripts/run_regression.py`, the single Python runner in this skill. Python 3.10+ is sufficient. Copy `assets/termination.example.json` to a local case file. The sample checks two terminating workers and one continuing worker. Set expected dates and amounts independently from the extract and its formula.

## Weekend Lab
Start with synthetic data. From the folder containing README.md run the command below. Use only demo unless the user asks for a different mode. No Oracle connection or credentials are used by demo.

```sh
python .agents/skills/hcm-extract-regression/scripts/run_regression.py demo
```

Explain the expected failures in missing and old-pay and the three passes in corrected. Retain the independent expected results in the JSON. For a new scenario, get the business rule from Payroll before implementing it. Never use demo output directories for a live run. A live run creates workers in TEST and requires explicit instructions and a configured, authorised nonproduction tenant. Never request secrets in chat.

## Run from the repository root

```sh
python .agents/skills/hcm-extract-regression/scripts/run_regression.py prepare case.json --out runs/preview
python .agents/skills/hcm-extract-regression/scripts/run_regression.py verify case.json --out runs/preview --file downloaded.csv
python .agents/skills/hcm-extract-regression/scripts/run_regression.py run case.json --out runs/test-001
```

`prepare` generates the HDL ZIPs, worker identifiers and expected results without contacting Fusion. Each run directory has its own identities. Use the person numbers in that directory's `manifest.json` when checking a file offline. Keep the local case and run directories out of source control if they contain tenant settings or output.

## Configure Fusion TEST before a live run

- Point `fusion_test_url` at the approved HTTPS TEST pod. Set environment variable `HCM_TEST_URL` to the same origin. Set `HCM_ACCESS_TOKEN` in the shell using your organisation's approved credential source. Optional `HCM_REST_ACCESS_TOKEN`, `HCM_FLOW_ACCESS_TOKEN` and `HCM_UCM_ACCESS_TOKEN` override it per service if needed. Use an account authorised for Worker and Salary HDL, submitting the test flow, and reading its WebCenter output. Keep tokens outside the case file and commit history.
- Fill in the TEST legal employer, business unit short code, legislation, registered HDL source owner, salary basis, and termination action/reason. The sample uses manual Person Numbers and simple annual salary bases. Compare the generated `Worker.dat` and `Salary.dat` with the TEST business object templates. Use `hdl.assignment_extra` and `hdl.work_relationship_extra` for tenant-required attributes. Verify separately that the new assignments meet the extract's eligibility requirements, including any payroll or payroll relationship assignments the interface expects.
- Use a dedicated test extract that selects the synthetic population. Set `flow_name`, `task_name`, and `legislative_data_group`. Configure the extract to produce the **formatted CSV via a WebCenter Content delivery option with an Integration Name**, give it an `integration_name`, and confirm that `getIntegrationContentId` resolves its final CSV for the extract task and flow instance. Confirm OAuth is accepted by all three endpoints on the TEST pod. The example uses plain synthetic HDL ZIPs over HTTPS and expects the CSV to be readable after download.
- Match the flow parameter names and values to **Refine Extracts**, including any date window or test population filter. Parameter values can use `{run_id}`, `{person_prefix}`, `{effective_date}`, and `{baseline_date}`. The sample starts in full mode. For `ATTRIB_OLD`, add a `baseline_parameters` object using the TEST flow's actual baseline settings, and put the normal changes-only settings in `parameters`. The runner establishes the baseline after initial salaries and before salary changes and terminations. Use a fresh baseline when comparing formula versions. Run change-only cases serially on a shared test extract so a parallel run cannot change its baseline.
- Match the CSV headers, date format, delimiter, and optional record-type column/value. With no record-type column, every data row is treated as a termination row. For a mixed extract, set the record type fields so continuing workers can still appear in other row types.

## Read the result

The runner stops on a failed load or flow. It polls existing requests by Oracle ID or unique flow name and never blindly repeats a write. If a submission is left without a confirmed ID, check the named data set or flow in Fusion before starting another run. For a recorded ID or an output that was still pending, rerun `run` with the same case and `--out` directory to continue. Use a fresh output directory for a new scenario. Test workers remain in TEST for investigation. If an interrupted Python process leaves a `.running` file, remove that file only after confirming the process has ended, then resume with the same directory.

Inspect `manifest.json` for the IDs and `result.json` for each assertion. Exit 0 means all comparisons passed, 1 means the output differed, and 2 means configuration, setup, or execution failed. Keep the payroll file and run evidence in authorised storage.

Oracle references

- [Load new hires with HDL](https://docs.oracle.com/en/cloud/saas/human-resources/tutorial-hdl-create-new-hires/index.html)
- [Automate HDL with REST](https://docs.oracle.com/en/cloud/saas/human-resources/fahdl/overview-of-automating-data-loading.html)
- [Flow Actions SOAP](https://docs.oracle.com/en/cloud/saas/human-resources/oeswh/flowactions-d19936e1598.html)
- [WebCenter Content Generic SOAP](https://www.oracle.com/technical-resources/articles/middleware/soa-webcenter-content-services.html)
