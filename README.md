# Fusion Weekend

Hands-on Oracle Fusion labs for developers and functional consultants. Each lab starts with a support question, uses fictional data and gives you a test you can run again.

## [Lab 01 · A missing employee in the payroll file](LAB-01.md)

The extract runs on 15 December. One employee left on the 11th, one left on the 15th after a pay rise and one is still employed. Can your test catch a missing termination **and** a salary that looks valid but belongs to the wrong date?

### Try it locally

Download this repository using **Code → Download ZIP**. Extract it and open the folder containing this README in VS Code. Keep the hidden `.agents` folder. From the project root, run the following with Python 3.10 or newer.

```sh
python .agents/skills/hcm-extract-regression/scripts/run_regression.py demo
```

The first two samples each contain a deliberate error. The corrected payroll file should have two rows and pass all three checks. Look for **DEMO PASS** at the end. No Fusion login or third-party Python packages are needed for this local command.

### Try it in Codex

Open the same folder in Codex and ask it to do the following.

> Use hcm-extract-regression. Run only the local demo. Explain which check fails in each sample. Add a case with a duplicate termination and rerun the demo. Keep the expected salaries unchanged. Do not connect to Fusion.

- [Lab guide and expected results](LAB-01.md)
- [Codex instructions](.agents/skills/hcm-extract-regression/SKILL.md)
- [Three fictional workers](.agents/skills/hcm-extract-regression/assets/termination.example.json)
- [Python script](.agents/skills/hcm-extract-regression/scripts/run_regression.py)

### Before using Fusion TEST

The demo tests the CSV checker locally. The optional live runner is a prototype for a dedicated test extract and creates records in Fusion TEST. It requires tenant-specific configuration and validation. Read the lab guide first. Keep real employee records, credentials, tenant details and payroll files out of this repository and public issues.

This is an independent learning project.
