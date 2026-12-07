"""Generate the synthetic policy corpus and its manifest.

Run:  python scripts/seed_policies.py

Everything written by this script is SYNTHETIC. "Novacrest Technologies" is a fictional
company invented for this exercise; no clause describes a real organisation. The corpus
is designed so that each requirement of the brief has something concrete to act on:

* three versions of one policy (superseded v1.0, current approved v2.0, draft v3.0)  -> FR-04, FR-05
* a policy and its SOP                                                             -> cross-document comparison
* two approved documents that disagree on one allowance                            -> conflict flagging
* a guidance note with no version, date or approval status                         -> unknown-status flagging
* an HR-confidential and an audit-restricted document, and a restricted draft      -> FR-07
* all three formats (PDF, DOCX, TXT)                                               -> FR-01

The manifest (data/policies/manifest.json) holds the governance metadata a policy admin
would enter at upload: visibility label, family and provenance. Title, version, effective
date, status, owner and supersession are read from the documents themselves.
"""
from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

COMPANY = "NOVACREST TECHNOLOGIES (FICTIONAL COMPANY)"
NOTICE = ("Notice: Synthetic document created for a hackathon exercise. Novacrest Technologies is fictional "
          "and this text does not describe any real organisation.")
SYNTHETIC = {"source": "synthetic", "issuer": "Novacrest Technologies (fictional)", "license": "Synthetic, created for this project"}
COMPLY_COMMIT = "aab484948d71417e35a079c0395bcf42e16a8dd9"
COMPLY_BASE = f"https://github.com/strongdm/comply/blob/{COMPLY_COMMIT}/themes/comply-soc2/policies"
PUBLIC = {"source": "public", "issuer": "strongDM Comply open-source SOC 2 policy templates",
          "license": "Apache-2.0", "visibility": "internal"}


def header(title: str | None, doc_id: str, version: str | None, effective: str | None, status: str | None,
           owner: str, classification: str, supersedes: str | None = None, first_line: str | None = None) -> list[str]:
    lines = [COMPANY]
    lines.append(f"Title: {title}" if title else first_line or "")
    lines.append(f"Document ID: {doc_id}")
    if version:
        lines.append(f"Version: {version}")
    if effective:
        lines.append(f"Effective Date: {effective}")
    if status:
        lines.append(f"Status: {status}")
    if supersedes:
        lines.append(f"Supersedes: {supersedes}")
    lines.append(f"Policy Owner: {owner}")
    lines.append(f"Classification: {classification}")
    lines.append(NOTICE)
    return lines


TRAVEL_V1 = {
    "file": "synthetic/travel_expense_policy_v1.0.txt",
    "manifest": {"family_id": "travel-expense-policy", "visibility": "internal", "doc_type": "policy"},
    "header": header("Travel and Expense Policy", "NCT-FIN-POL-002", "1.0", "1 April 2024", "Approved",
                     "Finance Controller", "Internal"),
    "sections": [
        ("1. Purpose", ["1.1 This policy sets out how employees of Novacrest Technologies plan business travel and claim the related expenses."]),
        ("2. Scope", [
            "2.1 This policy applies to all full-time and part-time employees travelling on company business.",
            "2.2 Contractors are covered only where their contract refers to this policy."]),
        ("3. Travel Booking and Approval", [
            "3.1 All business travel must be approved by the employee's line manager before booking.",
            "3.2 Domestic flights must be booked in economy class at least 7 days before departure.",
            "3.3 International travel requires additional approval from the department head."]),
        ("4. Expense Claims", [
            "4.1 Claims must be submitted within 30 days of trip completion.",
            "4.2 Claims must be submitted on the paper expense form and signed by the line manager.",
            "4.3 Original receipts are required for every expense above INR 1,000."]),
        ("5. Per Diem and Allowances", [
            "5.1 The domestic per diem for meals and incidentals is INR 1,500 per day.",
            "5.2 The international per diem is USD 60 per day."]),
        ("6. Accommodation", ["6.1 Hotel accommodation is reimbursed up to INR 5,000 per night for domestic travel."]),
        ("7. Non-Reimbursable Expenses", ["7.1 Personal entertainment, minibar charges and traffic fines are not reimbursable."]),
        ("8. Policy Owner and Review", ["8.1 This policy is owned by the Finance Controller and is reviewed every two years."]),
    ],
}

TRAVEL_V2 = {
    "file": "synthetic/travel_expense_policy_v2.0.pdf",
    "manifest": {"family_id": "travel-expense-policy", "visibility": "internal", "doc_type": "policy"},
    "header": header("Travel and Expense Policy", "NCT-FIN-POL-002", "2.0", "1 October 2026", "Approved",
                     "Finance Controller", "Internal", supersedes="Travel and Expense Policy v1.0"),
    "sections": [
        ("1. Purpose", ["1.1 This policy sets out how employees of Novacrest Technologies plan business travel and claim the related expenses."]),
        ("2. Scope", [
            "2.1 This policy applies to all full-time and part-time employees travelling on company business.",
            "2.2 Contractors are covered only where their contract refers to this policy.",
            "2.3 Interns travelling on company business are covered by this policy."]),
        ("3. Travel Booking and Approval", [
            "3.1 All business travel must be approved by the employee's line manager before booking.",
            "3.2 Domestic flights must be booked in economy class at least 14 days before departure.",
            "3.3 International travel requires additional approval from the department head.",
            "3.4 All bookings must be made through the corporate travel desk."]),
        ("4. Expense Claims", [
            "4.1 Claims must be submitted within 15 days of trip completion.",
            "4.2 Claims must be submitted through the online Expense Portal.",
            "4.3 Itemised receipts are required for every expense above INR 500.",
            "4.4 Claims submitted after the deadline are not reimbursed unless the Finance Controller accepts the late claim in writing."]),
        ("5. Per Diem and Allowances", [
            "5.1 The domestic per diem for meals and incidentals is INR 2,500 per day.",
            "5.2 The international per diem is USD 75 per day.",
            "5.3 Per diem is not payable for days on which meals are provided by the host or the event organiser.",
            "5.4 Home office equipment bought for an agreed remote work arrangement is reimbursed up to INR 10,000 per financial year."]),
        ("6. Accommodation", [
            "6.1 Hotel accommodation is reimbursed up to INR 7,000 per night for domestic travel.",
            "6.2 Hotel accommodation is reimbursed up to USD 180 per night for international travel."]),
        ("7. Non-Reimbursable Expenses", [
            "7.1 Personal entertainment, minibar charges and traffic fines are not reimbursable.",
            "7.2 Airline upgrades and seat selection fees are not reimbursable."]),
        ("8. Corporate Card", [
            "8.1 Corporate card statements must be reconciled in the Expense Portal within 10 days of the statement date.",
            "8.2 The corporate card must not be used for personal purchases."]),
        ("9. Exceptions", [
            "9.1 Requests for exceptions to this policy must be raised through the Policy Exception Procedure, which is maintained separately by the Policy Office.",
            "9.2 The handling of exception requests is outside the scope of this document."]),
        ("10. Policy Owner and Review", [
            "10.1 This policy is owned by the Finance Controller.",
            "10.2 This policy is reviewed every 12 months."]),
    ],
}

TRAVEL_V3 = {
    "file": "synthetic/travel_expense_policy_v3.0_draft.docx",
    "manifest": {"family_id": "travel-expense-policy", "visibility": "draft_restricted", "doc_type": "policy"},
    "header": header("Travel and Expense Policy", "NCT-FIN-POL-002", "3.0", "To be confirmed", "Draft",
                     "Finance Controller", "Draft - Policy Office only", supersedes="Travel and Expense Policy v2.0"),
    "sections": [
        ("1. Purpose", ["1.1 This draft proposes changes to how employees of Novacrest Technologies plan business travel and claim the related expenses."]),
        ("2. Scope", ["2.1 This policy applies to all employees, interns and contractors travelling on company business."]),
        ("3. Travel Booking and Approval", [
            "3.1 All business travel must be approved by the employee's line manager before booking.",
            "3.2 Domestic flights must be booked in economy class at least 21 days before departure.",
            "3.3 All bookings must be made through the corporate travel desk."]),
        ("4. Expense Claims", [
            "4.1 Claims must be submitted within 10 days of trip completion.",
            "4.2 Claims must be submitted through the online Expense Portal.",
            "4.3 Itemised receipts are required for every expense, whatever the amount."]),
        ("5. Per Diem and Allowances", [
            "5.1 The domestic per diem for meals and incidentals is INR 3,000 per day.",
            "5.2 The international per diem is USD 85 per day."]),
        ("6. Policy Owner and Review", ["6.1 This draft is owned by the Finance Controller and has not been approved."]),
    ],
}

LEAVE = {
    "file": "synthetic/leave_policy_v3.1.docx",
    "manifest": {"family_id": "leave-policy", "visibility": "internal", "doc_type": "policy"},
    "header": header("Leave Policy", "NCT-HR-POL-004", "3.1", "1 January 2026", "Approved",
                     "Head of Human Resources", "Internal", supersedes="Leave Policy v3.0"),
    "sections": [
        ("1. Purpose", ["1.1 This policy describes the types of leave available to employees of Novacrest Technologies and how leave is requested."]),
        ("2. Annual Leave", [
            "2.1 Full-time employees accrue 24 days of paid annual leave per calendar year.",
            "2.2 Up to 10 days of unused annual leave may be carried forward to the next calendar year.",
            "2.3 Carried-forward annual leave that is not used by 31 March lapses.",
            "2.4 Annual leave of more than 3 consecutive days must be requested at least 14 days in advance."]),
        ("3. Sick Leave", [
            "3.1 Employees are entitled to 12 days of paid sick leave per calendar year.",
            "3.2 A medical certificate is required for sick leave of more than 2 consecutive days.",
            "3.3 Unused sick leave does not carry forward and is not encashed."]),
        ("4. Parental Leave", [
            "4.1 Primary caregivers are entitled to 26 weeks of paid parental leave.",
            "4.2 Secondary caregivers are entitled to 4 weeks of paid parental leave, to be taken within 6 months of the birth or adoption."]),
        ("5. Bereavement Leave", ["5.1 Employees may take up to 5 days of paid bereavement leave on the death of an immediate family member."]),
        ("6. Leave Encashment", ["6.1 Up to 15 days of accrued annual leave may be encashed when an employee leaves the company."]),
        ("7. Public Holidays", ["7.1 The company observes 12 public holidays per calendar year, published by Human Resources each December."]),
        ("8. Requesting Leave", [
            "8.1 All leave must be requested in the HR Portal and agreed by the line manager before it is taken.",
            "8.2 Unplanned sick leave must be reported to the line manager before the start of the working day."]),
        ("9. Policy Owner and Review", ["9.1 This policy is owned by the Head of Human Resources and is reviewed every 12 months."]),
    ],
}

REMOTE = {
    "file": "synthetic/remote_work_policy_v1.2.pdf",
    "manifest": {"family_id": "remote-work-policy", "visibility": "internal", "doc_type": "policy"},
    "header": header("Remote Work Policy", "NCT-HR-POL-009", "1.2", "1 July 2025", "Approved",
                     "Head of Human Resources", "Internal"),
    "sections": [
        ("1. Purpose", ["1.1 This policy sets the conditions under which employees of Novacrest Technologies may work away from a company office."]),
        ("2. Eligibility", [
            "2.1 Employees who have completed their probation period may apply for a remote work arrangement.",
            "2.2 Roles that require physical presence on site are not eligible for remote work."]),
        ("3. Working Pattern", [
            "3.1 Employees may work remotely for up to 3 days per week.",
            "3.2 Core collaboration hours are 10:00 to 16:00 India Standard Time.",
            "3.3 Employees must be reachable by phone or chat during core collaboration hours."]),
        ("4. Agreement", [
            "4.1 A remote work arrangement must be agreed in writing by the line manager and recorded in the HR Portal.",
            "4.2 Remote work arrangements are reviewed every 6 months."]),
        ("5. Security", [
            "5.1 Company data must be accessed only from company-issued laptops.",
            "5.2 Remote connections to internal systems must use the company VPN.",
            "5.3 Lost or stolen devices must be reported to the IT Service Desk within 4 hours."]),
        ("6. Equipment and Allowances", [
            "6.1 The company provides a laptop, a headset and a monitor on request.",
            "6.2 Home office equipment is reimbursed up to INR 15,000 per financial year.",
            "6.3 Home internet costs are reimbursed up to INR 1,000 per month."]),
        ("7. Working From Another Country", [
            "7.1 Working remotely from outside India must be cleared by Human Resources and the Tax team at least 30 days in advance.",
            "7.2 Remote work from another country is limited to 20 working days per calendar year."]),
        ("8. Policy Owner and Review", ["8.1 This policy is owned by the Head of Human Resources and is reviewed every 12 months."]),
    ],
}

CONDUCT = {
    "file": "synthetic/code_of_conduct_v2.0.txt",
    "manifest": {"family_id": "code-of-conduct", "visibility": "internal", "doc_type": "policy"},
    # No "Title:" key on purpose: the title is taken from the first line after the banner.
    "header": [COMPANY.replace(" (FICTIONAL COMPANY)", ""), "Code of Conduct", "Document ID: NCT-CMP-POL-001", "Version: 2.0",
               "Effective Date: January 1, 2025", "Status: Approved", "Policy Owner: Chief Compliance Officer",
               "Classification: Internal", NOTICE],
    "title_first": True,
    "sections": [
        ("1. Our Commitments", ["1.1 Every employee of Novacrest Technologies is expected to act honestly, treat colleagues with respect and follow the law."]),
        ("2. Gifts and Hospitality", [
            "2.1 Employees must not accept gifts worth more than INR 2,000 from any supplier, customer or business partner.",
            "2.2 Gifts above this value must be declined or handed to the Compliance Office within 5 working days.",
            "2.3 Cash and cash equivalents must never be accepted as gifts."]),
        ("3. Conflicts of Interest", [
            "3.1 Employees must disclose any actual or potential conflict of interest to the Compliance Office within 10 days of becoming aware of it.",
            "3.2 Employees may not hold a financial interest of more than 5 percent in a competitor, supplier or customer."]),
        ("4. Confidential Information", ["4.1 Confidential information must not be shared outside the company without a signed non-disclosure agreement."]),
        ("5. Reporting Concerns", [
            "5.1 Concerns may be reported to the line manager, the Compliance Office or the Ethics Helpline.",
            "5.2 The Ethics Helpline accepts anonymous reports.",
            "5.3 The company does not tolerate retaliation against anyone who reports a concern in good faith."]),
        ("6. Breaches", ["6.1 Breaches of this Code may lead to disciplinary action."]),
        ("7. Policy Owner and Review", ["7.1 This Code is owned by the Chief Compliance Officer and is reviewed every two years."]),
    ],
}

SOP = {
    "file": "synthetic/expense_claims_sop_v1.3.txt",
    "manifest": {"family_id": "expense-claims-sop", "visibility": "internal", "doc_type": "sop"},
    "header": header("Expense Claims Standard Operating Procedure", "NCT-FIN-SOP-011", "1.3", "2026-10-01", "Approved",
                     "Finance Operations Manager", "Internal"),
    "sections": [
        ("1. Purpose", ["1.1 This procedure explains the steps for claiming business expenses under the Travel and Expense Policy."]),
        ("2. Submitting a Claim", [
            "2.1 Log in to the Expense Portal and create one expense report for each trip.",
            "2.2 Attach a scanned receipt for every expense above INR 500.",
            "2.3 Submit the expense report within 15 days of trip completion."]),
        ("3. Manager Review", [
            "3.1 The line manager must approve or return the expense report within 5 business days.",
            "3.2 A returned expense report must be corrected and resubmitted within 5 business days."]),
        ("4. Finance Processing", [
            "4.1 Finance Operations checks approved expense reports and pays reimbursements within 10 business days of manager approval.",
            "4.2 Reimbursements are paid to the employee's salary bank account."]),
        ("5. Foreign Currency", [
            "5.1 Expenses in a foreign currency are converted at the exchange rate shown on the corporate card statement.",
            "5.2 Where cash was used, the exchange rate published by the Finance team for the first day of the trip applies."]),
        ("6. Late and Rejected Claims", [
            "6.1 Late claims are routed to the Finance Controller for a decision.",
            "6.2 A rejected claim may be queried with Finance Operations within 10 business days of the rejection notice."]),
        ("7. Records", ["7.1 Expense reports and receipts are retained for 8 years."]),
        ("8. Procedure Owner and Review", ["8.1 This procedure is owned by the Finance Operations Manager and is reviewed every 12 months."]),
    ],
}

HR_CONF = {
    "file": "synthetic/hr_disciplinary_investigation_procedure_v1.0.docx",
    "manifest": {"family_id": "hr-disciplinary-investigation-procedure", "visibility": "hr_confidential", "doc_type": "sop"},
    "header": header("HR Disciplinary and Investigation Procedure", "NCT-HR-SOP-021", "1.0", "1 March 2026", "Approved",
                     "Head of Employee Relations", "HR Confidential"),
    "sections": [
        ("1. Purpose", ["1.1 This procedure sets out how Employee Relations investigates alleged misconduct and decides disciplinary sanctions."]),
        ("2. Investigation", [
            "2.1 An investigating officer from Employee Relations is appointed within 3 working days of a complaint being received.",
            "2.2 A misconduct investigation must be completed within 30 calendar days of the appointment of the investigating officer.",
            "2.3 The employee under investigation may be accompanied by a colleague at any investigation meeting."]),
        ("3. Suspension", [
            "3.1 An employee may be suspended on full pay for up to 14 calendar days while a misconduct investigation is in progress.",
            "3.2 Suspension beyond 14 calendar days must be authorised by the Head of Employee Relations."]),
        ("4. Disciplinary Sanctions", [
            "4.1 A first written warning remains on the employee's file for 6 months.",
            "4.2 A final written warning remains on the employee's file for 12 months.",
            ("table", [["Sanction", "Typical use", "Time on file"],
                       ["First written warning", "Minor misconduct", "6 months"],
                       ["Final written warning", "Repeated or serious misconduct", "12 months"],
                       ["Dismissal", "Gross misconduct", "Permanent record"]])]),
        ("5. Appeals", [
            "5.1 An employee may appeal a disciplinary decision within 7 working days of receiving the written outcome.",
            "5.2 Appeals are heard by a manager who was not involved in the original decision."]),
        ("6. Confidentiality", ["6.1 Disciplinary case files are accessible only to Employee Relations and the Head of Human Resources."]),
        ("7. Procedure Owner and Review", ["7.1 This procedure is owned by the Head of Employee Relations and is reviewed every 12 months."]),
    ],
}

AUDIT = {
    "file": "synthetic/internal_audit_investigation_policy_v1.1.pdf",
    "manifest": {"family_id": "internal-audit-investigation-policy", "visibility": "audit_restricted", "doc_type": "policy"},
    "header": header("Internal Audit Investigation Policy", "NCT-AUD-POL-003", "1.1", "1 February 2026", "Approved",
                     "Chief Audit Executive", "Audit Restricted"),
    "sections": [
        ("1. Purpose", ["1.1 This policy sets out how Internal Audit triages, investigates and reports suspected fraud."]),
        ("2. Triage of Allegations", [
            "2.1 Fraud allegations received through the Ethics Helpline are triaged by Internal Audit within 2 business days.",
            "2.2 Allegations involving senior management are escalated directly to the Chair of the Audit Committee."]),
        ("3. Sampling and Testing", [
            "3.1 Expense transactions above INR 500,000 are tested in full during every audit cycle.",
            "3.2 Expense transactions below that threshold are tested on a 10 percent random sample."]),
        ("4. Evidence Handling", [
            "4.1 Investigation evidence is stored in the restricted audit vault and retained for 7 years.",
            "4.2 Access to the audit vault is limited to Internal Audit staff named by the Chief Audit Executive."]),
        ("5. Reporting", [
            "5.1 Investigation findings are reported to the Audit Committee every quarter.",
            "5.2 Confirmed fraud above INR 1,000,000 is reported to the Audit Committee within 5 business days."]),
        ("6. Policy Owner and Review", ["6.1 This policy is owned by the Chief Audit Executive and is reviewed every 12 months."]),
    ],
}

# No version, effective date, status or owner anywhere: the system must flag it as unknown.
GUIDANCE = {
    "file": "synthetic/international_travel_claims_guidance_note.txt",
    "manifest": {"family_id": "international-travel-claims-guidance", "visibility": "internal", "doc_type": "guidance"},
    "header": ["Guidance Note: International Travel Claims", "Prepared by the Finance Helpdesk as a quick reference for travellers.",
               NOTICE],
    "sections": [
        ("1. Before You Travel", [
            "- Check visa and vaccination requirements for the destination country before booking.",
            "- Ask the travel desk for a forex card if the trip is longer than one week."]),
        ("2. Claiming After an International Trip", [
            "- International travel claims should be submitted within 20 days of return.",
            "- Keep boarding passes and attach them to the claim."]),
        ("3. Currency", ["- Record each expense in the currency in which it was paid."]),
    ],
}

SYNTHETIC_DOCS = [TRAVEL_V1, TRAVEL_V2, TRAVEL_V3, LEAVE, REMOTE, CONDUCT, SOP, HR_CONF, AUDIT, GUIDANCE]

PUBLIC_DOCS = [
    {"file": "public/password_policy.md", "family_id": "password-policy", "upstream": "password.md"},
    {"file": "public/remote_access_policy.md", "family_id": "remote-access-policy", "upstream": "remote.md"},
    {"file": "public/data_retention_policy.md", "family_id": "data-retention-policy", "upstream": "retention.md"},
    {"file": "public/security_incident_response_policy.md", "family_id": "security-incident-response-policy", "upstream": "incident.md"},
    {"file": "public/access_onboarding_termination_policy.md", "family_id": "access-onboarding-and-termination-policy", "upstream": "access.md"},
    {"file": "public/workstation_policy.md", "family_id": "workstation-policy", "upstream": "workstation.md"},
]


# ------------------------------------------------------------------------------ writers

def _flat_lines(doc: dict) -> list[str]:
    lines = list(doc["header"]) + [""]
    for heading, clauses in doc["sections"]:
        lines.append(heading)
        for clause in clauses:
            if isinstance(clause, tuple):
                lines.extend(" | ".join(row) for row in clause[1])
            else:
                lines.append(clause)
        lines.append("")
    return lines


def write_txt(path: Path, doc: dict) -> None:
    out: list[str] = []
    for line in _flat_lines(doc):
        out.extend(textwrap.wrap(line, width=92) or [""])   # hard-wrapped, like most plain-text policies
    path.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")


def write_docx(path: Path, doc: dict) -> None:
    import docx

    document = docx.Document()
    for i, line in enumerate(doc["header"]):
        paragraph = document.add_paragraph(line)
        if i == 0:
            paragraph.runs[0].bold = True
    for heading, clauses in doc["sections"]:
        document.add_heading(heading, level=1)
        for clause in clauses:
            if isinstance(clause, tuple):
                rows = clause[1]
                table = document.add_table(rows=len(rows), cols=len(rows[0]))
                table.style = "Table Grid"
                for r, row in enumerate(rows):
                    for c, value in enumerate(row):
                        table.cell(r, c).text = value
            else:
                document.add_paragraph(clause)
    document.core_properties.author = "Synthetic corpus generator"
    document.save(str(path))


def write_pdf(path: Path, doc: dict) -> None:
    import pymupdf

    width, height = pymupdf.paper_size("a4")
    margin, bottom = 60, 70
    pdf = pymupdf.open()
    state = {"page": pdf.new_page(width=width, height=height), "y": margin}

    def wrap(text: str, font: str, size: float) -> list[str]:
        lines, current = [], ""
        for word in text.split():
            trial = f"{current} {word}".strip()
            if pymupdf.get_text_length(trial, fontname=font, fontsize=size) <= width - 2 * margin:
                current = trial
            else:
                lines.append(current)
                current = word
        return lines + ([current] if current else [])

    def paragraph(text: str, font: str = "helv", size: float = 11, gap: float = 9) -> None:
        leading = size * 1.35
        for line in wrap(text, font, size):
            if state["y"] + leading > height - bottom:
                state["page"] = pdf.new_page(width=width, height=height)
                state["y"] = margin
            state["page"].insert_text((margin, state["y"] + size), line, fontname=font, fontsize=size)
            state["y"] += leading
        state["y"] += gap

    for i, line in enumerate(doc["header"]):
        paragraph(line, font="hebo" if i == 0 else "helv", size=11 if i else 12, gap=3)
    state["y"] += 12
    for heading, clauses in doc["sections"]:
        state["y"] += 6
        paragraph(heading, font="hebo", size=12.5, gap=8)
        for clause in clauses:
            paragraph(clause)

    title = next((l.split(":", 1)[1].strip() for l in doc["header"] if l.startswith("Title:")), path.stem)
    for number, page in enumerate(pdf, start=1):
        footer = f"Novacrest Technologies (fictional) | {title} | Page {number} of {len(pdf)}"
        page.insert_text((margin, height - 36), footer, fontname="helv", fontsize=8)
    pdf.set_metadata({"title": title, "author": "Synthetic corpus generator"})
    pdf.save(str(path), deflate=True, garbage=3, no_new_id=True)
    pdf.close()


WRITERS = {".txt": write_txt, ".docx": write_docx, ".pdf": write_pdf}


def build_manifest() -> dict:
    documents = []
    for doc in SYNTHETIC_DOCS:
        documents.append({"file": doc["file"], **doc["manifest"], **SYNTHETIC})
    for doc in PUBLIC_DOCS:
        documents.append({"file": doc["file"], "family_id": doc["family_id"], "doc_type": "policy", **PUBLIC,
                          "source_url": f"{COMPLY_BASE}/{doc['upstream']}"})
    return {
        "description": "Governance metadata supplied by the policy admin at upload. Title, version, effective date, "
                       "status, owner and supersession are extracted from the documents; missing values stay 'unknown'.",
        "documents": documents,
    }


def main(policy_dir: Path | None = None) -> Path:
    policy_dir = Path(policy_dir or ROOT / "data" / "policies")
    (policy_dir / "synthetic").mkdir(parents=True, exist_ok=True)
    (policy_dir / "public").mkdir(parents=True, exist_ok=True)
    for doc in SYNTHETIC_DOCS:
        target = policy_dir / doc["file"]
        WRITERS[target.suffix](target, doc)
        print(f"wrote {target.relative_to(policy_dir)}")
    manifest_path = policy_dir / "manifest.json"
    manifest_path.write_text(json.dumps(build_manifest(), indent=2) + "\n", encoding="utf-8")
    print(f"wrote {manifest_path.relative_to(policy_dir)}")
    return policy_dir


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
