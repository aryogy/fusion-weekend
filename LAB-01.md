# Fusion Weekend Lab — Would your payroll test catch the missing employee?

Start here. This exercise uses fictional workers and local CSV files. It checks your verifier. It does not prove that an Oracle formula or extract works in your tenant.

## 1. Run the lab

Unzip the whole project, including the hidden .agents folder. Open the folder containing this README in VS Code. Install [Codex for VS Code](https://learn.chatgpt.com/docs/codex/ide) and sign in if you want to use Codex. The Python exercise also works alone with [Python 3.10 or later](https://www.python.org/downloads/) and its standard library.

In Codex, try this prompt.

> Use the hcm-extract-regression skill. Run only the local demo. Show me what fails for each worker, explain why and compare the corrected file. Do not contact Fusion or use credentials.

Or run this in the VS Code terminal, from the folder containing this README.

```sh
python .agents/skills/hcm-extract-regression/scripts/run_regression.py demo
```

Use python3 or py -3 if that is how you start Python. No pip packages or Fusion account are needed. The Python demo runs locally. Using the Codex assistant itself requires access to Codex.

## 2. Read the results

The extract date is 15 December 2026. Check one row per terminated worker, using the annual salary on their termination date.

| Worker | Scenario | Expected termination CSV |
|---|---|---|
| W01 | Left 11 Dec | One row, 2026-12-11, 100000 |
| W02 | Pay rose from 90000 to 95000 on 13 Dec, left 15 Dec | One row, 2026-12-15, 95000 |
| W03 | Pay rose from 85000 to 87000 on 13 Dec, still employed | No row |

Each run creates a new folder under runs/. Each example contains payroll.csv, result.json and a worker mapping in manifest.json.

- **missing** omits W01. Only BACKDATED should fail.
- **old-pay** shows 90000 for W02. Only SAME_DAY should fail.
- **corrected** contains two rows. All three workers should pass, including W03.

The final line starts with DEMO PASS if both defects were detected and the corrected file passed. A failure inside the first two examples is deliberate.

## 3. Develop one more check

[Build a reusable Codex skill](https://learn.chatgpt.com/docs/build-skills). In this project, instructions live in .agents/skills/hcm-extract-regression/SKILL.md. The independent expected results live in assets/termination.example.json under that folder. The demo inputs and the comparison logic are in scripts/run_regression.py.

> Add an offline example that duplicates W01’s termination row. Check that only BACKDATED fails, leave the expected JSON unchanged and rerun the entire demo. Explain why a salary-only check misses this error.

Then ask Payroll about a rise entered on 16 December effective 10 December for W01. Agree on the expected correction before coding it. That scenario needs a second extract run and a new business rule.

## 4. Move to Fusion TEST when ready

The live runner is a prototype. It has not been validated against your tenant. It relies on an existing dedicated extract and does not create or deploy the extract or Fast Formula. Use only approved TEST access, synthetic workers and an isolated test delivery destination. Confirm there is no route to a real payroll provider. The live mode creates records that remain in TEST. Plan cleanup with your administrator.

1. Review Oracle’s [extract definition example](https://docs.oracle.com/en/cloud/saas/human-resources/fahex/define-extracts.html) and [Fast Formula contexts](https://docs.oracle.com/en/cloud/saas/human-resources/oapff/formula-contexts.html). Review the date used by your salary database item in your own formula type. Compile and test any change in TEST.
2. Copy .agents/skills/hcm-extract-regression/assets/termination.example.json to case.json in the root. Replace the placeholders with TEST values. Review the [HDL new hire tutorial](https://docs.oracle.com/en/cloud/saas/human-resources/tutorial-hdl-create-new-hires/index.html) and your tenant’s Worker and Salary templates.
3. Use the prepare command in SKILL.md to generate the HDL ZIPs locally. Inspect them before a load. For a changes-only extract, establish a fresh baseline before applying changes in each run.
4. Confirm your tenant’s authentication, [HDL automation](https://docs.oracle.com/en/cloud/saas/human-resources/fahdl/overview-of-automating-data-loading.html), [Flow Actions](https://docs.oracle.com/en/cloud/saas/human-resources/oeswh/flowactions-d19936e1598.html) and [WebCenter Content delivery](https://docs.oracle.com/en/cloud/saas/human-resources/fahex/guidelines-for-delivering-extracts.html). Match the CSV headers and integration name. Keep tokens out of prompts, files and source control.
5. Follow SKILL.md for authorised run mode or verify an existing synthetic CSV with the matching prepared manifest. Compare separate runs before and after the formula change using fresh test populations. Never use the demo directories for a tenant run.
