
# C:/HR_AIAgent/main.py

import json
import os
import re

from Agents.planner import Planner
from Agents.researcher import Researcher
from Agents.executor import Executor
from Agents.reviewer import Reviewer
from Agents.synthesizer import Synthesizer


DATA_FILE = "data.json"


# ----------------------------- Local helpers -----------------------------

def _ensure_db() -> dict:
    """Ensure JSON store exists and has required roots."""
    if not os.path.exists(DATA_FILE):
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump({"employees": {}, "interviewers": []}, f, indent=4)
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        db = json.load(f)
    db.setdefault("employees", {})
    db.setdefault("interviewers", [])
    return db


def _save_db(db: dict):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(db, f, indent=4)


def _set_employee_role(name: str, role: str):
    """Safely set/override an employee's role in JSON."""
    db = _ensure_db()
    key = name.capitalize()
    emp = db["employees"].get(key)
    if not emp:
        return
    emp["role"] = role
    db["employees"][key] = emp
    _save_db(db)


def _set_employee_ctc(name: str, ctc_value):
    """Set CTC (dict or None). We keep it None during early stages."""
    db = _ensure_db()
    key = name.capitalize()
    emp = db["employees"].get(key)
    if not emp:
        return
    emp["ctc"] = ctc_value
    db["employees"][key] = emp
    _save_db(db)


def _extract_pass_fail(user_input: str) -> str | None:
    """Derive 'Pass'/'Fail' from free-form text; return None if unclear."""
    low = user_input.lower()
    if re.search(r"\b(pass|passed|clear|cleared|success)\b", low):
        return "Pass"
    if re.search(r"\b(fail|failed|unsuccess|reject)\b", low):
        return "Fail"
    return None


def _detect_complete_interview_from_text(user_input: str) -> tuple[str | None, str | None]:
    """
    Returns a tuple (interview_type, result) from free-form text if present,
    where interview_type in {"Technical", "HR"} and result in {"Pass","Fail"} or None.
    """
    low = user_input.lower()
    i_type = None
    if "technical" in low or "tech" in low:
        i_type = "Technical"
    elif re.search(r"\bhr\b", low):
        i_type = "HR"
    result = _extract_pass_fail(user_input)
    # Consider it a completion intent only if text hints "complete/mark/update result"
    if any(k in low for k in ["complete", "mark", "update", "set", "result"]):
        return i_type, result
    return None, None


def _is_recruitment_initiation_task(task: str) -> bool:
    """Auto-create only for recruitment-initiating intents (add_employee)."""
    return task in {"add_employee"}


# ----------------------------- Orchestrator ------------------------------

def run_query(user_input: str):
    logs = []

    # 1) Plan
    planner = Planner()
    plan = planner.plan(user_input)
    logs.append({"planner": plan})

    task = plan.get("task", "unknown")
    target = plan.get("target", "general")
    details = plan.get("details", {}) or {}
    needs = plan.get("needs", []) or []

    researcher = Researcher()
    executor = Executor()
    reviewer = Reviewer()
    synth = Synthesizer()

    # --- Free-form completion fallback ---
    # If Planner didn't produce an explicit completion task, try parsing the text here.
    if task not in {
        "complete_technical_interview", "complete_hr_interview",
        "schedule_technical_interview", "schedule_hr_interview",
        "mark_aptitude_passed", "mark_aptitude_failed"
    }:
        i_type, result = _detect_complete_interview_from_text(user_input)
        if i_type:
            # Upgrade task on-the-fly (Planner-independent fallback)
            task = "complete_technical_interview" if i_type == "Technical" else "complete_hr_interview"
            details.setdefault("result", result)
            # If name wasn't extracted, keep it None → will be prompted via needs below.
            if not details.get("name"):
                needs.append("name")

    # Resolve missing info interactively (only for what we truly need)
    # Your choice A: Prompt for role when missing (for add_employee).
    interactive_fields_order = ["name", "role", "email", "file_name", "start_ts", "end_ts", "result"]
    if needs:
        # Deduplicate while preserving order
        seen = set()
        needs = [n for n in needs if (n not in seen and not seen.add(n))]
        for n in needs:
            prompt = f"Please provide {n}: "
            # For 'result' suggest options
            if n == "result":
                prompt = "Please provide interview result (Pass/Fail): "
            value = input(prompt).strip()
            details[n] = value if value else details.get(n)

    # 2) Route by task

    # ---------------------- Recruitment Initiation -----------------------
    if task == "add_employee":
        name = details.get("name")
        role = details.get("role")
        email = details.get("email")

        if not name:
            logs.append({"executor": {"error": "Missing name for add_employee"}})
            final, logs = synth.respond(task, {"error": "Please provide the candidate's name."}, logs)
            return final, logs

        if not role:
            # Choice A: always ask if role missing
            role = input(f"Role not provided for {name}. Please provide role: ").strip() or None
            details["role"] = role

        # If still no role, keep pipeline moving but mark needs role later
        if not role:
            # Give a temporary role marker
            role = "Unknown"

        exec_result = executor.add_employee(name, role, email)
        logs.append({"executor": exec_result})

        # Ensure **no CTC** for early stages (your requirement)
        # If executor set a default, we nullify it in early pipeline stages.
        db = _ensure_db()
        emp = db["employees"].get(name.capitalize())
        if emp:
            if emp.get("pipeline_stage", 0) <= 2:  # Referred/Aptitude states
                _set_employee_ctc(name, None)

        # Verify by fetching back
        employee = researcher.fetch_employee(name)
        review = reviewer.review_employee_result(task, employee)
        logs.append({"reviewer": review})

        if "error" in review:
            final, logs = synth.respond(task, {"error": review["error"]}, logs)
            return final, logs

        final, logs = synth.respond(task, {"employee": employee}, logs)
        return final, logs

    # --------------------------- Employee Reads --------------------------
    if task in {"check_status", "check_appraisal", "check_leaves", "check_ctc"}:
        name = details.get("name")
        if not name:
            logs.append({"researcher": "No name provided for employee-specific query."})
            final, logs = synth.respond(task, {"error": "Please specify the employee's name."}, logs)
            return final, logs

        employee = researcher.fetch_employee(name)
        # If a read-only query and employee not found, DO NOT auto-create.
        logs.append({"researcher": employee if employee else f"Employee '{name}' not found."})

        review = reviewer.review_employee_result(task, employee)
        logs.append({"reviewer": review})

        if "error" in review:
            final, logs = synth.respond(task, {"error": review["error"]}, logs)
            return final, logs

        final, logs = synth.respond(task, {"employee": employee}, logs)
        return final, logs

    # ---------------------------- Aptitude ops ---------------------------
    if task in {"mark_aptitude_passed", "mark_aptitude_failed"}:
        name = details.get("name")
        if not name:
            final, logs = synth.respond(task, {"error": "Please provide name."}, logs)
            return final, logs

        if task == "mark_aptitude_passed":
            res = executor.mark_aptitude_passed(name)
        else:
            res = executor.mark_aptitude_failed(name)
        logs.append({"executor": res})

        if "error" in res:
            final, logs = synth.respond(task, {"error": res["error"]}, logs)
            return final, logs

        # Verify and synthesize using latest record
        employee = researcher.fetch_employee(name)
        review = reviewer.review_employee_result(task, employee)
        logs.append({"reviewer": review})
        final, logs = synth.respond(task, {"employee": employee}, logs)
        return final, logs

    # ------------------------- Schedule Interviews -----------------------
    if task in {"schedule_technical_interview", "schedule_hr_interview"}:
        name = details.get("name")
        start_ts = details.get("start_ts")
        end_ts = details.get("end_ts")
        if not name:
            final, logs = synth.respond(task, {"error": "Please provide name."}, logs)
            return final, logs
        if not start_ts or not end_ts:
            final, logs = synth.respond(task, {"error": "Please provide start_ts and end_ts as 'YYYY-MM-DD HH:MM'."}, logs)
            return final, logs

        if task == "schedule_technical_interview":
            res = executor.schedule_technical_interview(name, start_ts, end_ts)
        else:
            res = executor.schedule_hr_interview(name, start_ts, end_ts)
        logs.append({"executor": res})

        if "error" in res:
            final, logs = synth.respond(task, {"error": res["error"]}, logs)
            return final, logs

        # Verify/synthesize
        employee = researcher.fetch_employee(name)
        review = reviewer.review_employee_result(task, employee)
        logs.append({"reviewer": review})
        final, logs = synth.respond(task, {"employee": employee}, logs)
        return final, logs

    # ------------------------ Complete Interviews ------------------------
    if task in {"complete_technical_interview", "complete_hr_interview"}:
        name = details.get("name")
        result = (details.get("result") or "").strip().capitalize()
        if not name:
            final, logs = synth.respond(task, {"error": "Please provide name."}, logs)
            return final, logs
        if result not in {"Pass", "Fail"}:
            # Try to infer from original user text; else ask
            inferred = _extract_pass_fail(user_input)
            if inferred:
                result = inferred
            else:
                result = (input("Interview result (Pass/Fail): ").strip().capitalize() or "Pass")

        iv_type = "Technical" if task == "complete_technical_interview" else "HR"
        res = executor.complete_interview(name, iv_type, result)
        logs.append({"executor": res})

        if "error" in res:
            final, logs = synth.respond(task, {"error": res["error"]}, logs)
            return final, logs

        employee = researcher.fetch_employee(name)
        review = reviewer.review_employee_result(task, employee)
        logs.append({"reviewer": review})
        final, logs = synth.respond(task, {"employee": employee}, logs)
        return final, logs

    # ----------------------- Final selection / reject --------------------
    if task in {"update_result_selected", "update_result_rejected"}:
        name = details.get("name")
        if not name:
            final, logs = synth.respond(task, {"error": "Please provide name."}, logs)
            return final, logs

        if task == "update_result_selected":
            res = executor.update_result_selected(name)
            logs.append({"executor": res})

            # OPTIONAL: Assign/override final role now (your requirement)
            role = details.get("role")
            if not role:
                yn = input(f"Do you want to assign/override final role for {name}? (y/n): ").strip().lower()
                if yn == "y":
                    role = input("Provide final role (e.g., SDE/QA/Manager): ").strip()
            if role:
                _set_employee_role(name, role)

            # Still keep CTC None unless you choose to set it later (keeps demo realistic)
            _set_employee_ctc(name, None)

        else:
            res = executor.update_result_rejected(name)
            logs.append({"executor": res})

        if "error" in res:
            final, logs = synth.respond(task, {"error": res["error"]}, logs)
            return final, logs

        employee = researcher.fetch_employee(name)
        review = reviewer.review_employee_result(task, employee)
        logs.append({"reviewer": review})
        final, logs = synth.respond(task, {"employee": employee}, logs)
        return final, logs

    # --------------------------- General HR policy -----------------------
    if task in {"general_hr_appraisal", "general_hr_leaves", "general_hr_ctc", "general_hr_policy"}:
        policy_payload = researcher.get_policy_answer_with_citations(user_input)
        # Keep both sections and citations in the log for transparency
        logs.append({
            "researcher": {
                "citations": policy_payload.get("citations", []),
                "sections": list(policy_payload.get("policy_excerpts", {}).keys())
            }
        })

        review = reviewer.review_general_policy(policy_payload)
        logs.append({"reviewer": review})

        if "error" in review:
            final, logs = synth.respond(task, {"error": review["error"]}, logs, user_input=user_input)
            return final, logs

        final, logs = synth.respond(task, policy_payload, logs, user_input=user_input)
        return final, logs

    # ------------------------------- Unknown -----------------------------
    final, logs = Synthesizer().respond("unknown", {"error": "Unknown task"}, logs)
    return final, logs


if __name__ == "__main__":
    print("HR AI Agent (type 'exit' to quit')")
    while True:
        try:
            query = input("\nUser: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not query or query.lower() in {"exit", "quit"}:
            break
        answer, log = run_query(query)
        print("\nAI:", answer)
        print("\n--- Agent Interaction Logs ---")
        for l in log:
            print(l)
