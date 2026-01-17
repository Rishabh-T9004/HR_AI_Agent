
# C:/HR_AIAgent/Agents/planner.py

import json
import re
from typing import Dict, Any, Optional, Tuple, List
from gemini_client import ask_gemini

# ----------------------------------------------------------------------
# Constants & Configuration
# ----------------------------------------------------------------------

EMPLOYEE_TASKS = {
    "add_employee",
    "check_status",
    "check_appraisal",
    "check_leaves",
    "check_ctc",
    "mark_aptitude_passed",
    "mark_aptitude_failed",
    "schedule_technical_interview",
    "schedule_hr_interview",
    "complete_technical_interview",
    "complete_hr_interview",
    "update_result_selected",
    "update_result_rejected",
    "upload_document",
    "index_document",
}

GENERAL_TASKS = {
    "general_hr_appraisal",
    "general_hr_leaves",
    "general_hr_ctc",
    "general_hr_policy",
}

# Normalization mapping
NORMALIZED_ROLES = {
    "SDE": ["DEV", "DEVELOPER", "ENGINEER", "SOFTWARE ENGINEER", "SOFTWARE DEVELOPER", "SDET"],
    "QA": ["QA", "QUALITY ASSURANCE", "TESTER"],
    "MANAGER": ["MANAGER", "PRODUCT MANAGER", "PROJECT MANAGER"],
}

# Flatten for easier lookup (case-insensitive via upper)
ROLE_MAP: Dict[str, str] = {}
for canonical, variants in NORMALIZED_ROLES.items():
    ROLE_MAP[canonical] = canonical
    for v in variants:
        ROLE_MAP[v] = canonical

# Canonical ordered lists for prompt stability
EMPLOYEE_TASKS_LIST = [
    "add_employee",
    "check_status",
    "check_appraisal",
    "check_leaves",
    "check_ctc",
    "mark_aptitude_passed",
    "mark_aptitude_failed",
    "schedule_technical_interview",
    "schedule_hr_interview",
    "complete_technical_interview",
    "complete_hr_interview",
    "update_result_selected",
    "update_result_rejected",
    "upload_document",
    "index_document"
]
GENERAL_TASKS_LIST = [
    "general_hr_appraisal",
    "general_hr_leaves",
    "general_hr_ctc",
    "general_hr_policy"
]


# ----------------------------------------------------------------------
# Planner Class
# ----------------------------------------------------------------------

class Planner:
    """
    Planner agent for HR system.
    Converts natural language requests into structured plans using LLM with deterministic fallback.
    """

    def plan(self, user_input: str, session_memory: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Analyze user input to determine the task, target, and extracted details.
        Always returns a dict with the full schema and never raises on LLM failure.
        """
        raw_llm_response: Optional[str] = None
        parsed_data: Optional[Dict[str, Any]] = None
        used_fallback = False
        confidence = 0.85
        rationale = "LLM classification successful."

        # --- LLM phase (safe) ---
        try:
            raw_llm_response = self._ask_llm(user_input, session_memory)
            parsed_data = self._parse_llm_json(raw_llm_response)
        except Exception:
            parsed_data = None

        # If LLM JSON is missing/invalid or task not recognized, use fallback and/or merge
        if not parsed_data or parsed_data.get("task") not in (EMPLOYEE_TASKS | GENERAL_TASKS | {"unknown"}):
            fallback_data = self._fallback_intent(user_input)

            if parsed_data:
                # Merge: use fallback task if unknown; fill missing details from fallback
                used_fallback = True
                confidence = 0.65
                rationale = "Merged LLM output with fallback extraction."
                if parsed_data.get("task") == "unknown":
                    parsed_data["task"] = fallback_data["task"]
                    parsed_data["target"] = fallback_data["target"]

                llm_details = parsed_data.get("details", {}) if isinstance(parsed_data.get("details"), dict) else {}
                fb_details = fallback_data.get("details", {})
                for k, v in fb_details.items():
                    if not llm_details.get(k) and v:
                        llm_details[k] = v
                parsed_data["details"] = llm_details
            else:
                # Pure fallback
                parsed_data = fallback_data
                used_fallback = True
                confidence = 0.55
                rationale = "Deterministic fallback (regex/keywords)."

        # --- Normalize + enrich + needs ---
        final_plan = self._normalize_and_enrich(parsed_data, session_memory)
        final_plan["raw_llm"] = raw_llm_response
        final_plan["used_fallback"] = used_fallback
        final_plan["confidence"] = confidence
        final_plan["rationale"] = rationale

        return final_plan

    # ---------------------------- LLM ----------------------------

    def _ask_llm(self, user_input: str, session_memory: Optional[Dict[str, Any]]) -> str:
        """Calls Gemini with a strict-JSON instruction."""
        context_str = ""
        if session_memory and session_memory.get("last_name"):
            context_str = f'Context: Last mentioned person was "{session_memory.get("last_name")}".'

        tasks_json = json.dumps({
            "employee_tasks": EMPLOYEE_TASKS_LIST,
            "general_tasks": GENERAL_TASKS_LIST
        })

        # All examples use double-quoted JSON to avoid teaching single quotes
        prompt = f"""
You are an HR Planner Agent. Analyze the user request and classify it.

Return ONLY valid JSON (no commentary, no markdown).

Allowed tasks (JSON):
{tasks_json}

Output Schema:
{{
  "task": "task_name_from_list_or_unknown",
  "target": "employee" or "general",
  "details": {{
    "name": "extracted_name_or_null",
    "role": "extracted_role_or_null",
    "email": "extracted_email_or_null",
    "doc_type": "resume|offer_letter|id_proof|other|null",
    "file_name": "extracted_filename_or_null",
    "start_ts": "YYYY-MM-DD HH:MM" or null,
    "end_ts": "YYYY-MM-DD HH:MM" or null,
    "result": "Pass|Fail|null"
  }}
}}

Guidance:
- "refer Raju for SDE" ->
  {{
    "task": "add_employee",
    "target": "employee",
    "details": {{"name": "Raju", "role": "SDE", "email": null, "doc_type": null, "file_name": null, "start_ts": null, "end_ts": null, "result": null}}
  }}

- "start hiring process for Jaggu" ->
  {{
    "task": "add_employee",
    "target": "employee",
    "details": {{"name": "Jaggu", "role": null, "email": null, "doc_type": null, "file_name": null, "start_ts": null, "end_ts": null, "result": null}}
  }}

- "did raju pass interview?" ->
  {{
    "task": "check_status",
    "target": "employee",
    "details": {{"name": "Raju", "role": null, "email": null, "doc_type": null, "file_name": null, "start_ts": null, "end_ts": null, "result": null}}
  }}

- "upload resume for Raju" ->
  {{
    "task": "upload_document",
    "target": "employee",
    "details": {{"name": "Raju", "doc_type": "resume", "file_name": null, "role": null, "email": null, "start_ts": null, "end_ts": null, "result": null}}
  }}

- "schedule technical interview for Raju 2026-01-20 15:00 to 16:00" ->
  {{
    "task": "schedule_technical_interview",
    "target": "employee",
    "details": {{"name": "Raju", "start_ts": "2026-01-20 15:00", "end_ts": "2026-01-20 16:00", "role": null, "email": null, "doc_type": null, "file_name": null, "result": null}}
  }}

- "complete technical interview for Raju pass" ->
  {{
    "task": "complete_technical_interview",
    "target": "employee",
    "details": {{"name": "Raju", "result": "Pass", "role": null, "email": null, "doc_type": null, "file_name": null, "start_ts": null, "end_ts": null}}
  }}

{context_str}
User Input: "{user_input}"
""".strip()

        return ask_gemini(prompt)

    def _parse_llm_json(self, raw: str) -> Optional[Dict[str, Any]]:
        """Parses JSON from LLM output, handling markdown fences and stray text."""
        if not raw:
            return None
        clean = raw.strip()
        # Remove ```json ... ``` fences if present
        if clean.startswith("```"):
            clean = re.sub(r"^```(?:json)?\s*", "", clean)
            clean = re.sub(r"\s*```$", "", clean)

        # Direct parse
        try:
            parsed = json.loads(clean)
            return parsed
        except json.JSONDecodeError:
            pass

        # Try to find first JSON object
        match = re.search(r"\{.*\}", clean, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except json.JSONDecodeError:
                return None
        return None

    # ----------------------- Deterministic Fallback -----------------------

    def _fallback_intent(self, user_input: str) -> Dict[str, Any]:
        """Deterministic fallback logic using regex and keywords (Choice C support)."""
        text = user_input.strip()
        low = text.lower()

        # Extraction
        name, role, email, doc_type, file_name, start_ts, end_ts = self._extract_name_role_email_doc_time(text)
        result = self._extract_result(text)

        # Classification
        task = "unknown"
        target = "general"

        # Recruitment initiation (auto-create allowed)
        if any(p in low for p in ["start hiring", "start hiring process", "create applicant", "hire "]):
            task = "add_employee"

        if "refer" in low and task == "unknown":
            task = "add_employee"

        # Status / joined / onboarded etc.
        elif any(k in low for k in ["status", "onboard", "onboarded", "joined", "joining"]):
            task = "check_status"

        # Appraisal
        elif "appraisal" in low:
            if "general" in low or "policy" in low or not name:
                task = "general_hr_appraisal"
            else:
                task = "check_appraisal"

        # Leaves
        elif "leave" in low or "leaves" in low or "pto" in low:
            if "general" in low or "policy" in low or not name:
                task = "general_hr_leaves"
            else:
                task = "check_leaves"

        # CTC
        elif any(k in low for k in ["ctc", "salary", "inhand", "in-hand", "in hand", "compensation", "payroll", "package"]):
            if "general" in low or "policy" in low or not name:
                task = "general_hr_ctc"
            else:
                task = "check_ctc"

        # Aptitude ops
        elif "aptitude" in low:
            if any(k in low for k in ["pass", "passed", "clear", "cleared"]):
                task = "mark_aptitude_passed"
            elif any(k in low for k in ["fail", "failed"]):
                task = "mark_aptitude_failed"

        # Scheduling interviews
        elif "interview" in low and "schedule" in low:
            if "tech" in low or "technical" in low:
                task = "schedule_technical_interview"
            elif re.search(r"\bhr\b", low):
                task = "schedule_hr_interview"

        # Completing interviews (Choice C free-form)
        elif any(k in low for k in ["complete", "mark", "update", "set", "result"]) and "interview" in low:
            if "tech" in low or "technical" in low:
                task = "complete_technical_interview"
            elif re.search(r"\bhr\b", low):
                task = "complete_hr_interview"
            # else leave as unknown for main to prompt further

        # Result selected/rejected
        elif any(k in low for k in ["selected", "rejected", "offer rolled", "offer rolled out"]):
            if any(q in low for q in ["mark", "set", "update"]):
                task = "update_result_selected" if "select" in low or "offer" in low else "update_result_rejected"
            else:
                # "is raju selected?" -> status check
                task = "check_status"

        # Upload/index
        elif "upload" in low:
            task = "upload_document"
        elif "index" in low:
            task = "index_document"
        elif "policy" in low or "hr policy" in low or "general" in low:
            task = "general_hr_policy"

        # Refine target
        if task in EMPLOYEE_TASKS:
            target = "employee"
        elif task in GENERAL_TASKS:
            target = "general"
        elif task == "unknown" and not name:
            task = "general_hr_policy"
            target = "general"

        return {
            "task": task,
            "target": target,
            "details": {
                "name": name,
                "role": role,
                "email": email,
                "doc_type": doc_type,
                "file_name": file_name,
                "start_ts": start_ts,
                "end_ts": end_ts,
                "result": result
            },
            "needs": [],  # Computed later
            "confidence": 0.55,
            "rationale": "Deterministic fallback (regex/keywords)",
            "used_fallback": True,
            "raw_llm": None
        }

    def _extract_result(self, text: str) -> Optional[str]:
        low = text.lower()
        if re.search(r"\b(pass|passed|clear|cleared|success)\b", low):
            return "Pass"
        if re.search(r"\b(fail|failed|unsuccess|reject)\b", low):
            return "Fail"
        return None

    def _extract_name_role_email_doc_time(self, text: str) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str], Optional[str], Optional[str], Optional[str]]:
        low = text.lower()

        # Name (expanded patterns)
        name = None
        name_patterns = [
            r"\brefer\s+([A-Za-z]+)",
            r"\b(?:start hiring(?: process)?|create applicant|hire)\s+(?:for\s+)?([A-Za-z]+)",
            r"\bstatus\s+(?:of|for)\s+([A-Za-z]+)",
            r"\bappraisal\s+(?:of|for)\s+([A-Za-z]+)",
            r"\bleaves?\s+(?:of|for)\s+([A-Za-z]+)",
            r"\bctc\s+(?:of|for)\s+([A-Za-z]+)",
            r"\b(?:technical|tech|hr)\s+interview\s+(?:of|for)\s+([A-Za-z]+)",
            r"\bfor\s+([A-Za-z]+)",
            r"\bof\s+([A-Za-z]+)",
            r"\b(?:is|did|has)\s+([A-Za-z]+)\b"  # "is raju onboarded?", "did raju pass..."
        ]
        for pat in name_patterns:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                name = m.group(1)
                break

        # Role
        role = None
        role_pat = r"\b(sde|developer|dev|engineer|software\s+engineer|software\s+developer|sdet|qa|quality\s+assurance|tester|manager|product\s+manager|project\s+manager)\b"
        m_role = re.search(role_pat, low)
        if m_role:
            role = m_role.group(1)

        # Email
        email = None
        email_pat = r"[\w\.-]+@[\w\.-]+\.\w+"
        m_email = re.search(email_pat, text)
        if m_email:
            email = m_email.group(0)

        # Doc Type & File Name
        doc_type = None
        file_name = None
        if "resume" in low or "cv" in low:
            doc_type = "resume"
        elif "offer" in low:
            doc_type = "offer_letter"
        elif any(x in low for x in ["id", "aadhaar", "aadhar", "adhaar", "pan", "passport"]):
            doc_type = "id_proof"
        elif "upload" in low:
            doc_type = "other"

        # Simple filename heuristic
        m_file = re.search(r"\b[\w.-]+\.(pdf|docx|txt|doc)\b", text, re.IGNORECASE)
        if m_file:
            file_name = m_file.group(0)

        # Time (allow YYYY-MM-DD HH:MM and YYYY/MM/DD HH:MM)
        start_ts = None
        end_ts = None
        ts_pat1 = r"\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}"
        ts_pat2 = r"\d{4}/\d{2}/\d{2}\s+\d{2}:\d{2}"
        timestamps = re.findall(ts_pat1, text) + re.findall(ts_pat2, text)
        if len(timestamps) >= 1:
            start_ts = timestamps[0]
        if len(timestamps) >= 2:
            end_ts = timestamps[1]

        return name, role, email, doc_type, file_name, start_ts, end_ts

    # ----------------------- Normalize & Needs -----------------------

    def _norm_name(self, name: Optional[str]) -> Optional[str]:
        if not name:
            return None
        clean = re.sub(r"[^\w\s]", "", name).strip()
        return clean.split()[0].capitalize() if clean else None

    def _norm_role(self, role: Optional[str]) -> Optional[str]:
        if not role:
            return None
        clean = re.sub(r"[^\w\s]", "", role).upper().strip()
        clean = re.sub(r"\s+", " ", clean)
        return ROLE_MAP.get(clean, "SDE" if clean in {"DEV", "DEVELOPER", "ENGINEER", "SOFTWARE ENGINEER", "SOFTWARE DEVELOPER", "SDET"} else clean)

    def _compute_needs(self, task: str, details: Dict[str, Any]) -> List[str]:
        needs: List[str] = []
        if task == "add_employee":
            # Your Choice A: ask for role if missing
            if not details.get("name"): needs.append("name")
            if not details.get("role"): needs.append("role")
            if not details.get("email"): needs.append("email")

        if task in EMPLOYEE_TASKS and task != "add_employee":
            if not details.get("name"):
                needs.append("name")

        if task.startswith("schedule_"):
            if not details.get("start_ts"): needs.append("start_ts")
            if not details.get("end_ts"): needs.append("end_ts")

        if task.startswith("complete_"):
            if not details.get("result"): needs.append("result")

        if task == "upload_document":
            if not details.get("file_name"): needs.append("file_name")

        return needs

    def _normalize_and_enrich(self, data: Dict[str, Any], session_memory: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        task = data.get("task", "unknown")

        # Target inference
        if task in EMPLOYEE_TASKS:
            data["target"] = "employee"
        elif task in GENERAL_TASKS:
            data["target"] = "general"
        else:
            data["target"] = "general"

        # Ensure details dict exists
        if "details" not in data or not isinstance(data["details"], dict):
            data["details"] = {}

        details = data["details"]

        # Name via memory if missing for employee target
        raw_name = details.get("name")
        if not raw_name and session_memory and data["target"] == "employee":
            raw_name = session_memory.get("last_name")

        # Normalize fields
        details["name"] = self._norm_name(raw_name)
        details["role"] = self._norm_role(details.get("role"))

        # Ensure all keys exist
        for k in ["email", "doc_type", "file_name", "start_ts", "end_ts", "result"]:
            if k not in details:
                details[k] = None

        # Compute needs
        data["needs"] = self._compute_needs(task, details)

        # Defaults for confidence & rationale if missing
        data.setdefault("confidence", 0.75 if task != "unknown" else 0.4)
        data.setdefault("rationale", "LLM+fallback planning")

        return data
