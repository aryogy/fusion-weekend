#!/usr/bin/env python3
"""Prepare, run, or verify an Oracle Fusion TEST HCM Extract regression case."""
import argparse
import base64
import csv
import datetime as dt
import email.policy
import hashlib
import io
import json
import os
import re
import sys
import time
import uuid
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
from email.parser import BytesParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import ZIP_DEFLATED, ZipFile

HDL = "/hcmRestApi/resources/11.13.18.05/dataLoadDataSets"
FLOW = "/hcmService/FlowActionsService"
UCM = "/idcws/GenericSoapPort"
SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/"
FLOW_NS = "http://xmlns.oracle.com/apps/hcm/processFlows/core/flowActionsService/"
PARAM_NS = "http://xmlns.oracle.com/apps/hcm/processFlows/core/flowControllerService/"
UCM_NS = "http://www.oracle.com/UCM"
MAX_RESPONSE = 24 * 1024 * 1024


class RegressionError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def save_json(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def hdl_date(value):
    return dt.date.fromisoformat(value).strftime("%Y/%m/%d")


def amount(value):
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise RegressionError(f"Invalid salary amount {value!r}") from exc
    if not number.is_finite():
        raise RegressionError("Salary must be a finite decimal")
    return number


def validate(case):
    dates, flow, spec = case["dates"], case["flow"], case["csv"]
    hire, effective, baseline = (dt.date.fromisoformat(dates[k]) for k in ("hire", "effective", "baseline"))
    if not hire <= baseline < effective:
        raise RegressionError("Dates must satisfy hire <= baseline < effective")
    if flow["baseline_parameters"] is not None and not flow["baseline_parameters"]:
        raise RegressionError("Set baseline_parameters to null or provide its flow parameters")
    if not flow["parameters"]:
        raise RegressionError("Supply the extract flow parameters")
    if (len(spec["delimiter"]) != 1 or spec["delimiter"] in "\r\n"
            or bool(spec["record_type_column"]) != bool(spec["termination_record_type"])):
        raise RegressionError("Use a one-character CSV delimiter and set both record-type fields or neither")
    worker_ids = [worker["id"] for worker in case["workers"]]
    if not worker_ids or len(set(worker_ids)) != len(worker_ids):
        raise RegressionError("Supply at least one worker with a unique case ID")
    if any(not re.fullmatch(r"[A-Z0-9_]{1,24}", label) for label in worker_ids):
        raise RegressionError("Worker case IDs must use uppercase letters, digits, or underscores")
    for worker in case["workers"]:
        amount(worker["starting_salary"])
        end = dt.date.fromisoformat(worker["termination_date"]) if worker["termination_date"] else None
        if end and (not hire <= end <= effective or (flow["baseline_parameters"] and end <= baseline)):
            raise RegressionError(f"{worker['id']} termination is outside the test period")
        change = worker.get("salary_change")
        if change:
            day = dt.date.fromisoformat(change["date"])
            if not hire < day <= (end or effective) or (flow["baseline_parameters"] and day <= baseline):
                raise RegressionError(f"{worker['id']} salary change is outside the test period")
            amount(change["salary"])
        expected = worker["expected_termination"]
        if expected is not None:
            dt.date.fromisoformat(expected["date"])
            amount(expected["salary"])


def package(path, name, sections, settings=()):
    lines = list(settings)
    for component, columns, rows in sections:
        lines.append(f"METADATA|{component}|" + "|".join(columns))
        for row in rows:
            cells = [str(value) if value is not None else "" for value in row]
            if len(cells) != len(columns) or any(re.search(r"[|\r\n]", cell) for cell in cells):
                raise RegressionError(f"Invalid HDL values for {component}")
            lines.append(f"MERGE|{component}|" + "|".join(cells))
    with ZipFile(path, mode="w", compression=ZIP_DEFLATED) as archive:
        archive.writestr(name + ".dat", "\n".join(lines) + "\n")


def fixtures(case, manifest, out):
    hdl = case["hdl"]
    owner, employer = hdl["source_owner"], hdl["legal_employer"]
    day = hdl_date(case["dates"]["hire"])
    owner_fields = ("SourceSystemOwner", "SourceSystemId")
    relationship_extra = hdl.get("work_relationship_extra", {})
    assignment_extra = hdl.get("assignment_extra", {})
    create = [
        ("Worker", owner_fields + ("EffectiveStartDate", "PersonNumber", "StartDate", "DateOfBirth", "ActionCode"), []),
        ("PersonName", owner_fields + ("EffectiveStartDate", "PersonId(SourceSystemId)", "NameType", "LegislationCode", "LastName", "FirstName"), []),
        ("WorkRelationship", owner_fields + ("PersonId(SourceSystemId)", "LegalEmployerName", "DateStart", "WorkerType", "PrimaryFlag") + tuple(relationship_extra), []),
        ("WorkTerms", owner_fields + ("PeriodOfServiceId(SourceSystemId)", "ActionCode", "EffectiveStartDate", "EffectiveSequence", "EffectiveLatestChange", "AssignmentName", "AssignmentNumber", "PrimaryWorkTermsFlag"), []),
        ("Assignment", owner_fields + ("ActionCode", "EffectiveStartDate", "EffectiveSequence", "EffectiveLatestChange", "WorkTermsAssignmentId(SourceSystemId)", "AssignmentName", "AssignmentNumber", "AssignmentStatusTypeCode", "PersonTypeCode", "BusinessUnitShortCode", "PrimaryAssignmentFlag") + tuple(assignment_extra), []),
    ]
    for component, columns, _ in create:
        if len(columns) != len(set(columns)) or any(re.search(r"[|\r\n]", name) for name in columns):
            raise RegressionError(f"Invalid extra HDL headers for {component}")
    salary_cols = owner_fields + ("AssignmentId(SourceSystemId)", "DateFrom", "SalaryAmount", "SalaryBasisName", "ActionCode", "MultipleComponents")
    starting, changes, terms = [], [], []
    for worker in case["workers"]:
        label = worker["id"]
        person = manifest["people"][label]
        rel, work_terms, assignment = person + "_WR", person + "_WT", person + "_ASG"
        create[0][2].append((owner, person, day, person, day, "1990/01/01", "HIRE"))
        create[1][2].append((owner, person + "_NAME", day, person, "GLOBAL", hdl["legislation"], person, "Test"))
        create[2][2].append((owner, rel, person, employer, day, "E", "Y", *relationship_extra.values()))
        create[3][2].append((owner, work_terms, rel, "HIRE", day, "1", "Y", work_terms, work_terms, "Y"))
        create[4][2].append((owner, assignment, "HIRE", day, "1", "Y", work_terms, assignment, assignment, "ACTIVE_PROCESS", hdl["person_type"], hdl["business_unit"], "Y", *assignment_extra.values()))
        basis = hdl["salary_basis"]
        starting.append((owner, person + "_SAL0", assignment, day, worker["starting_salary"], basis, "HIRE", "N"))
        if change := worker.get("salary_change"):
            changes.append((owner, person + "_SAL1", assignment, hdl_date(change["date"]), change["salary"], basis, "CHANGE_SALARY", "N"))
        if worker["termination_date"]:
            terms.append((owner, rel, person, employer, "Y", hdl_date(worker["termination_date"]), hdl["termination_action"], hdl["termination_reason"]))
    batches = [
        ("workers", "Worker", create, (), len(case["workers"])),
        ("starting-salaries", "Salary", [("Salary", salary_cols, starting)], (), len(starting)),
    ]
    if changes:
        batches.append(("salary-changes", "Salary", [("Salary", salary_cols, changes)], (), len(changes)))
    if terms:
        columns = owner_fields + ("PersonId(SourceSystemId)", "LegalEmployerName", "TerminateWorkRelationshipFlag", "ActualTerminationDate", "ActionCode", "ReasonCode")
        batches.append(("terminations", "Worker", [("WorkRelationship", columns, terms)], ("SET PURGE_FUTURE_CHANGES N",), len(terms)))
    for stage, name, sections, settings, _ in batches:
        package(out / (stage + ".zip"), name, sections, settings)
    return [(stage, minimum) for stage, _, _, _, minimum in batches]


def local_name(tag):
    return tag.rsplit("}", 1)[-1]


def output_content_id(parent):
    fields = {"contentid", "integrationcontentid", "ucmcontentid", "documentname", "ddocname"}
    values = {node.text.strip() for node in parent.iter()
              if local_name(node.tag).casefold() in fields and node.text and node.text.strip()}
    if len(values) > 1:
        raise RegressionError("Multiple WebCenter content IDs returned for this integration. Configure one formatted CSV delivery")
    return next(iter(values), None)


def field(parent, name, value, namespace):
    ET.SubElement(parent, f"{{{namespace}}}{name}").text = str(value)


def result_node(root):
    for node in root.iter():
        if local_name(node.tag) == "result":
            return node
    raise RegressionError("SOAP response is missing its result element")


def xml_response(data):
    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        raise RegressionError("Unexpected XML document declaration in Oracle response")
    root = ET.fromstring(data)
    for node in root.iter():
        if local_name(node.tag) == "Fault":
            raise RegressionError("Oracle SOAP fault. Inspect the named flow or service diagnostics in TEST")
    return root


def soap_message(content_type, data):
    if not content_type.lower().startswith("multipart/"):
        return xml_response(data), {}
    message = BytesParser(policy=email.policy.default).parsebytes(
        b"Content-Type: " + content_type.encode("ascii") + b"\r\n\r\n" + data
    )
    parts = list(message.iter_parts())
    if not parts:
        raise RegressionError("Oracle returned an empty multipart SOAP response")
    start = (message.get_param("start") or "").strip("<>")
    root_part = next((part for part in parts if part.get("Content-ID", "").strip("<>") == start), None) if start else parts[0]
    if root_part is None:
        raise RegressionError("SOAP response root attachment was missing")
    attachments = {part.get("Content-ID", "").strip("<>"): part.get_payload(decode=True)
                   for part in parts if part is not root_part}
    return xml_response(root_part.get_payload(decode=True)), attachments


def ucm_file(root, attachments):
    for node in root.iter():
        if node.attrib.get("name") == "StatusCode" and (node.text or "").strip().startswith("-"):
            raise RegressionError("WebCenter GET_FILE failed for the run's content ID")
    files = [node for node in root.iter() if local_name(node.tag) == "File"]
    if len(files) != 1:
        raise RegressionError(f"Expected one WebCenter output file, received {len(files)}")
    for node in files[0].iter():
        href = node.attrib.get("href", "")
        if href.startswith("cid:") and unquote(href[4:]) in attachments:
            return attachments[unquote(href[4:])]
        if local_name(node.tag) == "Contents" and node.text and node.text.strip():
            return base64.b64decode("".join(node.text.split()), validate=True)
    raise RegressionError("WebCenter response did not contain the file bytes as Base64 or MTOM")


class Oracle:
    def __init__(self, origin, tokens):
        self.origin = origin
        self.tokens = tokens
        self.opener = build_opener(NoRedirect())

    def http(self, path, service, data=None, headers=None):
        request = Request(self.origin + path, data=data, headers={
            "Authorization": "Bearer " + self.tokens[service], **(headers or {})
        })
        try:
            with self.opener.open(request, timeout=45) as response:
                content = response.read(MAX_RESPONSE + 1)
                if len(content) > MAX_RESPONSE:
                    raise RegressionError("Oracle response exceeded the limit for this synthetic test")
                return response.headers.get("Content-Type", ""), content
        except HTTPError as exc:
            raise RegressionError(f"Oracle {service} returned HTTP {exc.code} for {path}") from exc
        except (URLError, TimeoutError) as exc:
            raise RegressionError(f"Oracle {service} connection failed or timed out for {path}") from exc

    def rest(self, path, payload=None):
        headers = {"Accept": "application/json", "REST-Framework-Version": "4"}
        if payload is not None:
            headers["Content-Type"] = "application/vnd.oracle.adf.action+json"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        return json.loads(self.http(HDL + path, "REST", data, headers)[1])

    def soap(self, path, service, operation, action):
        envelope = ET.Element(f"{{{SOAP_NS}}}Envelope")
        ET.SubElement(envelope, f"{{{SOAP_NS}}}Body").append(operation)
        return soap_message(*self.http(path, service, ET.tostring(envelope, encoding="utf-8", xml_declaration=True), {
            "Content-Type": "text/xml; charset=utf-8",
            "Accept": "text/xml, multipart/related",
            "SOAPAction": '"' + action + '"',
        }))

    def flow(self, operation, parameters):
        ns = FLOW_NS + "types/"
        node = ET.Element(f"{{{ns}}}{operation}")
        for key, value in parameters:
            if key == "parameterValues":
                item = ET.SubElement(node, f"{{{ns}}}{key}")
                for name, param in value:
                    field(item, name, param, PARAM_NS)
            else:
                field(node, key, value, ns)
        root, _ = self.soap(FLOW, "FLOW", node, FLOW_NS + operation)
        return result_node(root)

    def download(self, content_id):
        node = ET.Element(f"{{{UCM_NS}}}GenericRequest", {"webKey": "cs"})
        service = ET.SubElement(node, f"{{{UCM_NS}}}Service", {"IdcService": "GET_FILE"})
        document = ET.SubElement(service, f"{{{UCM_NS}}}Document")
        for key, value in (("dDocName", content_id), ("RevisionSelectionMethod", "Latest")):
            ET.SubElement(document, f"{{{UCM_NS}}}Field", {"name": key}).text = value
        return ucm_file(*self.soap(UCM, "UCM", node, "GenericSoapOperation"))


def poll(check, label, timeout, delay):
    end = time.monotonic() + timeout
    while True:
        value = check()
        if value is not None:
            return value
        remaining = end - time.monotonic()
        if remaining <= 0:
            raise RegressionError(f"Timed out waiting for {label}; resume with the same --out directory")
        time.sleep(min(delay, remaining))


def record(manifest, out):
    save_json(out / "manifest.json", manifest)


def confirmed(state, key, callback, recovery, persist):
    if state.get(key) == "pending":
        raise RegressionError(f"Unconfirmed submission. Reconcile {recovery} in Fusion before starting another run")
    if key not in state:
        state[key] = "pending"
        persist()
        state[key] = callback()
        persist()
    return state[key]


def hdl_batch(api, out, manifest, stage, minimum, limit, delay):
    state = manifest["hdl"].setdefault(stage, {})
    name = f"{manifest['run_id']}-{stage}"
    persist = lambda: record(manifest, out)
    if state.get("complete"):
        return

    def upload():
        data = (out / (stage + ".zip")).read_bytes()
        response = api.rest("/action/uploadFile", {
            "content": base64.b64encode(data).decode("ascii"),
            "fileName": name + ".zip", "fileEncryption": "NONE",
        })["result"]
        if response.get("Status") != "SUCCESS" or not response.get("ContentId"):
            raise RegressionError(f"HDL upload did not return a content ID for {name}")
        return response["ContentId"]

    content_id = confirmed(state, "content_id", upload, f"upload {name}.zip", persist)

    def submit():
        response = api.rest("/action/createFileDataSet", {
            "contentId": content_id, "dataSetName": name,
            "fileAction": "IMPORT_AND_LOAD", "fileEncryption": "NONE",
        })["result"]
        if response.get("Status") != "SUCCESS" or not str(response.get("RequestId", "")).isdigit():
            raise RegressionError(f"HDL did not return a request ID for {name}")
        return str(response["RequestId"])

    request_id = confirmed(state, "request_id", submit, f"HDL data set {name}", persist)
    print(f"HDL {stage} | request {request_id}", flush=True)

    def check():
        result = api.rest("/" + quote(request_id, safe="") + "?onlyData=true")
        stages = [result.get(name) for name in ("TransferStatusCode", "ImportStatusCode", "LoadStatusCode")]
        errors = [int(result.get(name) or 0) for name in ("FileLineImportErrorCount", "ObjectLoadErrorCount")]
        failed = {"ERROR", "ORA_IN_ERROR", "FAILED", "STOPPED", "CANCELED", "CANCELLED", "ORA_STOPPED", "ORA_CANCELLED", "ROLLBACK", "ROLLED_BACK"}
        if failed.intersection([result.get("DataSetStatusCode"), *stages]) or any(errors):
            raise RegressionError(f"HDL {stage} failed, request {request_id}. Check Import and Load Data for the error messages")
        if stages[1:] == ["SUCCESS", "SUCCESS"]:
            total, loaded = int(result["ObjectTotalCount"]), int(result["ObjectSuccessCount"])
            if total < minimum or loaded != total or int(result.get("ObjectUnprocessedCount") or 0):
                raise RegressionError(f"HDL {stage}, request {request_id}: expected at least {minimum} objects, loaded {loaded} of {total}")
            return loaded
        return None

    state["object_count"] = poll(check, f"HDL {stage}", limit, delay)
    state["complete"] = True
    persist()


def flow_parameters(case, manifest, mode):
    context = {
        "run_id": manifest["run_id"], "person_prefix": manifest["run_id"] + "-",
        "effective_date": case["dates"]["effective"], "baseline_date": case["dates"]["baseline"],
    }
    return [("parameterValues", (
        ("ParameterName", name), ("ParameterValue", str(value).format_map(context)),
    )) for name, value in case["flow"][mode].items()]


def run_flow(api, out, manifest, flow, stage, params, limit, delay):
    run_name = f"{manifest['run_id']}-{stage}"
    state = manifest["flows"].setdefault(stage, {"name": run_name})
    persist = lambda: record(manifest, out)
    lookup = [
        ("flowInstanceName", run_name), ("flowTaskInstanceName", flow["task_name"]),
        ("legislativeDataGroupName", flow["legislative_data_group"]),
    ]
    if state.get("complete"):
        return lookup

    def submit():
        result = api.flow("submitFlow", [
            ("flowName", flow["flow_name"]), *params, ("flowInstanceName", run_name),
            ("legislativeDataGroupName", flow["legislative_data_group"]), ("recurringFlag", "false"),
        ])
        if (result.text or "").strip().lower() not in {"true", "1"}:
            raise RegressionError(f"Oracle did not confirm flow submission for {run_name}")
        return True

    confirmed(state, "submitted", submit, f"flow {run_name}", persist)
    print(f"Flow {stage} | {run_name}", flush=True)
    success = {"COMPLETED", "SUCCESS", "SUCCEEDED"}
    failure = {"ERROR", "FAILED", "CANCELLED", "CANCELED", "ROLLED_BACK", "COMPLETED_WITH_ERRORS", "IN_ERROR", "STOPPED"}

    def check():
        result = api.flow("getFlowTaskInstanceStatus", lookup)
        status = (result.text or "").strip().upper().replace(" ", "_")
        if status in failure:
            raise RegressionError(f"Fusion flow {run_name} failed with status {status}")
        return status if status in success else None

    state["status"] = poll(check, run_name, limit, delay)
    state["complete"] = True
    persist()
    return lookup


def live(case, manifest, out, batches, limit, delay):
    origin = case["fusion_test_url"].rstrip("/")
    parsed = urlsplit(origin)
    if (origin != os.environ.get("HCM_TEST_URL", "").rstrip("/") or parsed.scheme != "https"
            or not parsed.hostname or parsed.hostname.endswith(".invalid") or parsed.username is not None
            or parsed.path or parsed.query or parsed.fragment):
        raise RegressionError("Set fusion_test_url and HCM_TEST_URL to the same approved HTTPS TEST origin")
    if "REPLACE_WITH_" in json.dumps(case):
        raise RegressionError("Replace the TEST tenant placeholders before running")
    default = os.environ.get("HCM_ACCESS_TOKEN", "")
    tokens = {service: os.environ.get(f"HCM_{service}_ACCESS_TOKEN", default).strip() for service in ("REST", "FLOW", "UCM")}
    if not all(tokens.values()):
        raise RegressionError("Load the TEST service access tokens into the shell before running")
    flow = case["flow"]
    regular_params = flow_parameters(case, manifest, "parameters")
    baseline_params = flow_parameters(case, manifest, "baseline_parameters") if flow["baseline_parameters"] else None
    api = Oracle(origin, tokens)
    for index, (stage, count) in enumerate(batches):
        hdl_batch(api, out, manifest, stage, count, limit, delay)
        if index == 1 and baseline_params:
            run_flow(api, out, manifest, flow, "baseline", baseline_params, limit, delay)
    lookup = run_flow(api, out, manifest, flow, "extract", regular_params, limit, delay)
    state = manifest["flows"]["extract"]

    def content_id():
        result = api.flow("getIntegrationContentId", [*lookup, ("integrationName", flow["integration_name"])])
        return output_content_id(result)

    if not state.get("content_id"):
        state["content_id"] = poll(content_id, "formatted WebCenter output content ID", limit, delay)
        record(manifest, out)
    path = out / "payroll.csv"
    content = api.download(state["content_id"])
    path.write_bytes(content)
    return path


def verify(case, manifest, file, out):
    spec = case["csv"]
    person_col, date_col, salary_col = (spec[key] for key in ("person_column", "termination_date_column", "salary_column"))
    type_col = spec["record_type_column"]
    required = {person_col, date_col, salary_col} | ({type_col} if type_col else set())
    results = []
    rows = {person: [] for person in manifest["people"].values()}
    with file.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter=spec["delimiter"], strict=True)
        headers = reader.fieldnames or []
        if not required.issubset(headers) or len(headers) != len(set(headers)):
            results.append({"test": "CSV headers", "status": "FAIL", "detail": f"Expected unique headers including {sorted(required)}"})
        else:
            for row in reader:
                if None in row or any(value is None for value in row.values()):
                    results.append({"test": f"CSV line {reader.line_num}", "status": "FAIL", "detail": "Wrong number of columns"})
                    continue
                if type_col and row[type_col].strip() != spec["termination_record_type"]:
                    continue
                person = row[person_col].strip()
                if person in rows:
                    rows[person].append(row)
                else:
                    results.append({"test": f"CSV line {reader.line_num}", "status": "FAIL", "detail": "Unexpected termination row for a person outside the test population"})
    for worker in case["workers"]:
        label = worker["id"]
        actual = rows[manifest["people"][label]]
        expected = worker["expected_termination"]
        wanted = int(expected is not None)
        issues = []
        if len(actual) != wanted:
            issues.append(f"expected {wanted} termination rows, found {len(actual)}")
        elif wanted:
            actual_date = actual[0][date_col].strip()
            actual_salary = actual[0][salary_col].strip()
            try:
                parsed_date = dt.datetime.strptime(actual_date, spec["date_format"]).date().isoformat()
            except ValueError:
                parsed_date = None
            if parsed_date != expected["date"]:
                issues.append(f"expected date {expected['date']}, found {actual_date or 'blank'}")
            try:
                matches = amount(actual_salary) == amount(expected["salary"])
            except RegressionError:
                matches = False
            if not matches:
                issues.append(f"expected salary {expected['salary']}, found {actual_salary or 'blank'}")
        results.append({"test": label, "status": "FAIL" if issues else "PASS",
                        "detail": "; ".join(issues) if issues else f"{wanted} expected termination rows verified"})
    passed = all(result["status"] == "PASS" for result in results)
    save_json(out / "result.json", {"run_id": manifest["run_id"], "passed": passed, "checks": results})
    for result in results:
        print(f"{result['status']} | {result['test']} | {result['detail']}")
    return 0 if passed else 1


def demo():
    """Offline demonstration using independent CSV examples and the real verifier."""
    case = load_json(Path(__file__).resolve().parents[1] / "assets" / "termination.example.json")
    validate(case)
    directory = Path("runs") / ("weekend-" + uuid.uuid4().hex[:10])
    directory.mkdir(parents=True)
    ids = {"BACKDATED": "W01", "SAME_DAY": "W02", "CONTINUING": "W03"}
    # Test data is intentionally separate from the expectations in the JSON.
    first = ["W01", "2026-12-11", "100000"]
    second = ["W02", "2026-12-15", "95000"]
    examples = [
        ("missing", [second], ["BACKDATED"]),
        ("old-pay", [first, ["W02", "2026-12-15", "90000"]], ["SAME_DAY"]),
        ("corrected", [first, second], []),
    ]
    for name, rows, expected_failures in examples:
        out = directory / name
        out.mkdir()
        run_id = directory.name + "-" + name
        manifest = {"run_id": run_id, "people": ids, "offline_demo": True}
        record(manifest, out)
        path = out / "payroll.csv"
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["PERSON_NUMBER", "TERMINATION_DATE", "ANNUAL_SALARY"])
            writer.writerows(rows)
        print(f"\n{name} | expected failures: {', '.join(expected_failures) or 'none'}")
        code = verify(case, manifest, path, out)
        actual = load_json(out / "result.json")["checks"]
        failures = [check["test"] for check in actual if check["status"] == "FAIL"]
        if (failures != expected_failures or code != int(bool(expected_failures))
                or [check["test"] for check in actual] != list(ids)):
            print(f"Unexpected checks. Inspect {out}", file=sys.stderr)
            return 1
    print(f"\nDEMO PASS | Both defects detected. Corrected CSV passed all three checks. Files: {directory}")
    return 0


def main():
    if sys.argv[1:] == ["demo"]:
        try:
            return demo()
        except (RegressionError, OSError, ValueError, TypeError, KeyError, csv.Error) as exc:
            print(f"ERROR | {exc}", file=sys.stderr)
            return 2
    parser = argparse.ArgumentParser(description=__doc__, epilog="For the self-contained offline lab, pass demo as the only argument.")
    parser.add_argument("mode", choices=("prepare", "run", "verify"))
    parser.add_argument("case", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--file", type=Path, help="Existing formatted CSV for verify mode")
    parser.add_argument("--timeout", type=int, default=900, help="Wait limit per Oracle stage in seconds")
    parser.add_argument("--poll", type=int, default=15, help="Seconds between Oracle status checks")
    args = parser.parse_args()
    if args.timeout <= 0 or args.poll <= 0 or (args.mode == "verify") != bool(args.file):
        parser.error("Use positive wait values and supply --file only for verify mode")
    lock_path = args.out / ".running"
    locked = False
    try:
        case = load_json(args.case)
        validate(case)
        digest = hashlib.sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()
        args.out.mkdir(parents=True, exist_ok=True)
        with lock_path.open("x", encoding="utf-8") as lock:
            locked = True
            lock.write(f"{os.getpid()}\n")
        path = args.out / "manifest.json"
        if path.exists():
            manifest = load_json(path)
            if manifest.get("case_digest") != digest:
                raise RegressionError("Use the original case with this run directory, or choose a new directory")
        elif args.mode == "verify":
            raise RegressionError("Run prepare in this output directory before verifying a CSV")
        else:
            run_id = "HX" + uuid.uuid4().hex[:12].upper()
            manifest = {"run_id": run_id, "case_digest": digest, "hdl": {}, "flows": {},
                        "people": {worker["id"]: f"{run_id}-{index:02}" for index, worker in enumerate(case["workers"], 1)},
                        "expected": {worker["id"]: worker["expected_termination"] for worker in case["workers"]}}
            record(manifest, args.out)
        if args.mode == "verify":
            return verify(case, manifest, args.file, args.out)
        batches = fixtures(case, manifest, args.out)
        if args.mode == "prepare":
            print(f"Prepared {len(batches)} HDL ZIPs and manifest | {args.out}")
            return 0
        output = live(case, manifest, args.out, batches, args.timeout, args.poll)
        return verify(case, manifest, output, args.out)
    except (RegressionError, OSError, ValueError, TypeError, KeyError, ET.ParseError, csv.Error) as exc:
        print(f"ERROR | {exc}", file=sys.stderr)
        return 2
    finally:
        if locked:
            lock_path.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
