
# C:/HR_AIAgent/Agents/executor.py

import json
import os
from typing import Dict, Any, Optional, List
from datetime import datetime

DATA_FILE = "data.json"

# A simple, realistic hiring pipeline
HIRING_PIPELINE: List[str] = [
    "Referred",                         # 0
    "Aptitude Pending",                 # 1
    "Aptitude Completed",               # 2
    "Technical Interview Scheduled",    # 3
    "Technical Interview Completed",    # 4
    "HR Interview Scheduled",           # 5
    "HR Interview Completed",           # 6
    "Offer Pending",                    # 7
    "Selected",                         # 8
    "Rejected"                          # 9 (terminal)
]

def _parse_dt(s: Optional[str]) -> Optional[datetime]:
    """Parse 'YYYY-MM-DD HH:MM' or 'YYYY/MM/DD HH:MM' to datetime or None."""
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


class Executor:
    """
    Executor agent:
      - Mutates the JSON data store.
      - Manages the hiring pipeline and interview scheduling.
    """

    # ----------------- DB helpers -----------------

    def _ensure_db(self) -> Dict[str, Any]:
        """Ensures JSON exists with 'employees' and 'interviewers' roots."""
        if not os.path.exists(DATA_FILE):
            with open(DATA_FILE, "w", encoding="utf-8") as f:
                json.dump({"employees": {}, "interviewers": []}, f, indent=4)
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            db = json.load(f)
        db.setdefault("employees", {})
        db.setdefault("interviewers", [])
        # Seed a tiny interviewer pool if empty
        if not db["interviewers"]:
            db["interviewers"] = [
                {"name": "Priya", "email": "priya@example.com", "skill": "SDE"},
                {"name": "Karan", "email": "karan@example.com", "skill": "SDE"},
                {"name": "Anita", "email": "anita.hr@example.com", "skill": "HR"}
            ]
            self._save_db(db)
        return db

    def _save_db(self, db: Dict[str, Any]):
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(db, f, indent=4)

    def _find_employee(self, db: Dict[str, Any], name: str) -> Optional[Dict[str, Any]]:
        if not name:
            return None
        return db["employees"].get(name.capitalize())

    def _put_employee(self, db: Dict[str, Any], emp: Dict[str, Any]):
        db["employees"][emp["name"]] = emp

    def _add_event(self, emp: Dict[str, Any], stage: str, details: Optional[Dict[str, Any]] = None):
        emp.setdefault("history", [])
        emp["history"].append({
            "stage": stage,
            "at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "details": details or {}
        })

    def _has_overlap(self, db: Dict[str, Any], interviewer_name: str, start: datetime, end: datetime) -> bool:
        """Return True if interviewer has any overlapping Scheduled interview."""
        for emp in db["employees"].values():
            for iv in emp.get("interviews", []):
                if iv.get("interviewer") != interviewer_name:
                    continue
                if iv.get("status") != "Scheduled":
                    continue
                s = _parse_dt(iv.get("start_ts"))
                e = _parse_dt(iv.get("end_ts"))
                if not s or not e:
                    continue
                # overlapping if ranges intersect
                if s < end and e > start:
                    return True
        return False

    # ----------------- Operations -----------------

    def add_employee(self, name: str, role: str, email: Optional[str] = None) -> Dict[str, Any]:
        """
        Referral → Not hired. Set:
        - status = "Aptitude Pending"
        - pipeline_stage = 1
        - aptitude_mail_sent = True
        - initialize interviews/history
        """
        db = self._ensure_db()
        key = name.capitalize()
        existed = key in db["employees"]
        emp = db["employees"].get(key, {})

        emp.update({
            "name": key,
            "email": email or emp.get("email"),
            "role": role,
            "status": "Aptitude Pending",
            "pipeline_stage": 1,
            "aptitude_mail_sent": True,
            "leaves_left": emp.get("leaves_left", 14),
            "ctc": emp.get("ctc", {"base": 800000, "bonus": 100000, "in_hand": 62000}),
            "next_appraisal": emp.get("next_appraisal", "2026-12-01"),
        })
        emp.setdefault("interviews", [])
        self._add_event(emp, "Referred", {"note": "Candidate referred"})
        self._add_event(emp, "Aptitude Pending", {"email_sent": True})

        db["employees"][key] = emp
        self._save_db(db)

        return {
            "message": f"{key} referred successfully. Aptitude test email sent.",
            "result": "updated" if existed else "added",
            "status": emp["status"],
            "employee": emp
        }

    def mark_aptitude_passed(self, name: str) -> Dict[str, Any]:
        db = self._ensure_db()
        emp = self._find_employee(db, name)
        if not emp:
            return {"error": "Employee not found"}
        # Only valid if was pending
        if emp.get("status") not in {"Aptitude Pending", "Referred"}:
            return {"error": f"Invalid transition from '{emp.get('status')}' to 'Aptitude Completed'."}

        emp["status"] = "Aptitude Completed"
        emp["pipeline_stage"] = 2
        self._add_event(emp, "Aptitude Completed", {"passed": True})
        self._put_employee(db, emp)
        self._save_db(db)
        return {"message": "Aptitude marked as passed.", "employee": emp}

    def mark_aptitude_failed(self, name: str) -> Dict[str, Any]:
        db = self._ensure_db()
        emp = self._find_employee(db, name)
        if not emp:
            return {"error": "Employee not found"}
        emp["status"] = "Rejected"
        emp["pipeline_stage"] = len(HIRING_PIPELINE) - 1
        self._add_event(emp, "Rejected", {"reason": "Aptitude failed"})
        self._put_employee(db, emp)
        self._save_db(db)
        return {"message": "Aptitude marked as failed. Candidate rejected.", "employee": emp}

    def schedule_technical_interview(self, name: str, start_ts: str, end_ts: str) -> Dict[str, Any]:
        return self._schedule_interview(name, "Technical", "SDE", start_ts, end_ts)

    def schedule_hr_interview(self, name: str, start_ts: str, end_ts: str) -> Dict[str, Any]:
        return self._schedule_interview(name, "HR", "HR", start_ts, end_ts)

    def _schedule_interview(self, name: str, iv_type: str, skill: str, start_ts: str, end_ts: str) -> Dict[str, Any]:
        db = self._ensure_db()
        emp = self._find_employee(db, name)
        if not emp:
            return {"error": "Employee not found"}

        start = _parse_dt(start_ts)
        end = _parse_dt(end_ts)
        if not start or not end or not (end > start):
            return {"error": "Invalid start/end timestamps. Use 'YYYY-MM-DD HH:MM'."}

        # Pick first free interviewer with the skill
        interviewer = None
        for ivr in db["interviewers"]:
            if ivr.get("skill") != skill:
                continue
            if not self._has_overlap(db, ivr["name"], start, end):
                interviewer = ivr
                break
        if not interviewer:
            return {"error": f"No free interviewer found for skill '{skill}' in the requested slot."}

        iv_record = {
            "type": iv_type,                      # "Technical" or "HR"
            "start_ts": start_ts,
            "end_ts": end_ts,
            "interviewer": interviewer["name"],
            "status": "Scheduled",                # Scheduled / Completed / Cancelled
            "result": None                        # Pass / Fail
        }
        emp.setdefault("interviews", []).append(iv_record)

        if iv_type == "Technical":
            emp["status"] = "Technical Interview Scheduled"
            emp["pipeline_stage"] = 3
        else:
            emp["status"] = "HR Interview Scheduled"
            emp["pipeline_stage"] = 5

        self._add_event(emp, f"{iv_type} Interview Scheduled", {
            "interviewer": interviewer["name"],
            "start_ts": start_ts, "end_ts": end_ts
        })
        self._put_employee(db, emp)
        self._save_db(db)

        return {
            "message": f"{iv_type} interview scheduled with {interviewer['name']} from {start_ts} to {end_ts}.",
            "employee": emp,
            "interviewer": interviewer
        }

    def complete_interview(self, name: str, iv_type: str, result: str) -> Dict[str, Any]:
        """Mark the latest scheduled interview of a given type as completed with Pass/Fail."""
        db = self._ensure_db()
        emp = self._find_employee(db, name)
        if not emp:
            return {"error": "Employee not found"}

        iv_list = [iv for iv in emp.get("interviews", []) if iv.get("type") == iv_type and iv.get("status") == "Scheduled"]
        if not iv_list:
            return {"error": f"No scheduled {iv_type} interview found to complete."}

        # Complete the most recent scheduled interview of that type
        iv_list[-1]["status"] = "Completed"
        iv_list[-1]["result"] = "Pass" if result.lower().startswith("p") else "Fail"

        # Update status based on result/type
        if iv_type == "Technical":
            emp["status"] = "Technical Interview Completed"
            emp["pipeline_stage"] = 4
            self._add_event(emp, "Technical Interview Completed", {"result": iv_list[-1]["result"]})
        else:
            emp["status"] = "HR Interview Completed"
            emp["pipeline_stage"] = 6
            self._add_event(emp, "HR Interview Completed", {"result": iv_list[-1]["result"]})

        self._put_employee(db, emp)
        self._save_db(db)
        return {"message": f"{iv_type} interview marked as completed ({iv_list[-1]['result']}).", "employee": emp}

    def update_result_selected(self, name: str) -> Dict[str, Any]:
        db = self._ensure_db()
        emp = self._find_employee(db, name)
        if not emp:
            return {"error": "Employee not found"}
        emp["status"] = "Selected"
        emp["pipeline_stage"] = 8
        self._add_event(emp, "Selected", {})
        self._put_employee(db, emp)
        self._save_db(db)
        return {"message": "Candidate marked as Selected.", "employee": emp}

    def update_result_rejected(self, name: str) -> Dict[str, Any]:
        db = self._ensure_db()
        emp = self._find_employee(db, name)
        if not emp:
            return {"error": "Employee not found"}
        emp["status"] = "Rejected"
        emp["pipeline_stage"] = 9
        self._add_event(emp, "Rejected", {})
        self._put_employee(db, emp)
        self._save_db(db)
        return {"message": "Candidate marked as Rejected.", "employee": emp}
