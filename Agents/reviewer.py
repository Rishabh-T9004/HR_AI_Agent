
# C:/HR_AIAgent/Agents/reviewer.py

from typing import Dict, Any, Optional, List
from datetime import datetime

ALLOWED_STATUS = {
    "Referred",
    "Aptitude Pending",
    "Aptitude Completed",
    "Technical Interview Scheduled",
    "Technical Interview Completed",
    "HR Interview Scheduled",
    "HR Interview Completed",
    "Offer Pending",
    "Selected",
    "Rejected"
}

def _parse_dt(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


class Reviewer:
    """
    Reviewer agent:
      - Validates employee lookups for employee-specific tasks.
      - Ensures general policy answers include citations.
      - Returns HOW verification was performed for transparency.
    """

    def _base_employee_checks(self, employee: Dict[str, Any]) -> List[str]:
        checks = []
        # 1) Status is a known pipeline value
        st = employee.get("status")
        if st in ALLOWED_STATUS:
            checks.append(f"status='{st}' is in allowed pipeline values")
        else:
            checks.append(f"status='{st}' is NOT in allowed values")
        # 2) Interviews structure well-formed
        for iv in employee.get("interviews", []):
            if iv.get("status") == "Scheduled":
                s = _parse_dt(iv.get("start_ts")); e = _parse_dt(iv.get("end_ts"))
                if s and e and e > s:
                    checks.append(f"interview slot valid for {iv.get('type')} ({iv.get('start_ts')}–{iv.get('end_ts')})")
                else:
                    checks.append(f"interview slot INVALID for {iv.get('type')}")
        return checks

    def review_employee_result(self, task: str, employee: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if employee is None:
            return {"error": "Employee not found. Please provide a valid name."}

        checks = self._base_employee_checks(employee)
        errors = [c for c in checks if "NOT" in c or "INVALID" in c]

        # Task-specific field requirements
        required = {
            "check_status": ["status"],
            "check_appraisal": ["next_appraisal"],
            "check_leaves": ["leaves_left"],
            "check_ctc": ["ctc"],
        }.get(task, [])

        missing = [f for f in required if f not in employee or employee.get(f) is None]
        if missing:
            return {
                "error": f"Missing fields in employee record: {', '.join(missing)}",
                "method": "json_employee_record",
                "checks": checks
            }

        if errors:
            return {
                "error": "One or more structural validations failed.",
                "method": "json_employee_record",
                "checks": checks
            }

        # Build a concise explanation of what we verified
        explanation = (
            f"Verified from data.json → employees['{employee.get('name','?')}']: "
            f"status='{employee.get('status')}'. "
            f"Checked interview objects and required fields for task='{task}'."
        )

        return {
            "validated": True,
            "method": "json_employee_record",
            "checks": checks,
            "explanation": explanation
        }

    def review_general_policy(self, policy_payload: Dict[str, Any]) -> Dict[str, Any]:
        citations = policy_payload.get("citations", [])
        excerpts = policy_payload.get("policy_excerpts", {})
        if not citations:
            return {"error": "No policy citations present for general HR answer."}

        # Minimal sanity: cited sections must exist in excerpts
        cited_ok = all(c.replace("HR Policy ", "") in excerpts for c in citations)
        checks = [
            f"citations count = {len(citations)}",
            "all citations map to retrieved sections" if cited_ok else "found citation(s) without matching text"
        ]

        if not cited_ok:
            return {
                "error": "Citations did not map to retrieved sections.",
                "method": "policy_citations",
                "checks": checks
            }

        explanation = (
            "Grounded answer verified via policy citations: "
            + ", ".join(citations)
            + ". Reviewer ensured cited sections were actually retrieved."
        )

        return {
            "validated": True,
            "method": "policy_citations",
            "checks": checks,
            "explanation": explanation
        }
