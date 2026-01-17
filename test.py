
# # hr_agent_orchestrator.py
# # Self-contained, offline HR multi-agent system for 5 scenarios:
# # Referral, Status, Appraisal, Leave Balance, CTC/In-hand
# # Agents: Planner, Researcher, Executor, Reviewer, Synthesizer
# # Works on Python 3.10+, no external dependencies.

# from __future__ import annotations
# import re, json, math, sys
# from dataclasses import dataclass, field
# from datetime import date, datetime, timedelta
# from typing import Dict, Any, List, Optional, Tuple


# # ---------------------------
# # Mock HR "database"
# # ---------------------------

# class HRDataStore:
#     """
#     Minimal in-memory store to support the 5 scenarios.
#     """

#     def __init__(self):
#         # Employees keyed by name (simplified demo)
#         self.employees: Dict[str, Dict[str, Any]] = {
#             "raju": {
#                 "employee_id": "E123",
#                 "name": "Raju",
#                 "role": "Software Engineer",
#                 "location": "Bengaluru",
#                 "doj": "2023-08-01",
#                 "current_status": "Active",
#                 "manager": "Jedi Pradeep",
#                 "department": "Engineering",
#                 "ctc_annual_inr": 1800000,  # ₹18 LPA (demo)
#                 "last_appraisal_date": "2025-08-01",
#                 "last_rating": 3,  # 1..5
#                 "probation_complete": True,
#                 "leave_balance": {
#                     "CL": 12,  # Casual Leave
#                     "SL": 8,   # Sick Leave
#                     "EL": 10,  # Earned Leave
#                 },
#             }
#         }

#         # Candidate/referral pipeline (empty initially)
#         self.candidates: Dict[str, Dict[str, Any]] = {}   # key "raju" if referred as external candidate
#         self.referrals: List[Dict[str, Any]] = []

#         # Appraisal & leave policies (simplified)
#         self.policies: Dict[str, Any] = {
#             "appraisal_cycle_months": 12,
#             "min_tenure_months": 6,      # before first appraisal
#             "leave_types": ["CL", "SL", "EL"],
#             "carry_forward_limit_EL": 30,
#             "ctc_rules": {
#                 # extremely simplified component model for demo
#                 "basic_pct": 0.40,                 # of monthly CTC
#                 "hra_pct_of_basic": 0.40,          # of basic
#                 "special_allowance_pct": 0.20,     # of monthly CTC
#                 "lta_pct_of_basic": 0.10,          # of basic (annualized notionally)
#                 "employer_pf_pct_of_basic": 0.12,  # employer contribution (part of CTC)
#                 "employee_pf_pct_of_basic": 0.12,  # employee deduction
#                 "employee_pf_cap_monthly": 1800,   # cap for demo
#                 "professional_tax_monthly": 200,   # KA PT (demo)
#             },
#         }

#     # helpers
#     @staticmethod
#     def parse_date(s: str) -> date:
#         return datetime.strptime(s, "%Y-%m-%d").date()

#     def get_employee(self, name: str) -> Optional[Dict[str, Any]]:
#         return self.employees.get(name.lower())

#     def get_candidate(self, name: str) -> Optional[Dict[str, Any]]:
#         return self.candidates.get(name.lower())

#     def add_referral(self, candidate_name: str, role: str, referred_by: str = "User") -> Dict[str, Any]:
#         key = candidate_name.lower()
#         now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
#         cand = self.candidates.get(key)
#         if not cand:
#             cand = {
#                 "name": candidate_name,
#                 "applied_role": role,
#                 "status": "New",
#                 "referred_by": referred_by,
#                 "created_at": now,
#                 "missing_fields": ["email", "phone"],  # to be filled later
#             }
#             self.candidates[key] = cand
#         referral = {
#             "candidate_name": candidate_name,
#             "role": role,
#             "referred_by": referred_by,
#             "created_at": now,
#             "candidate_key": key,
#         }
#         self.referrals.append(referral)
#         return {"candidate": cand, "referral": referral}


# # ---------------------------
# # Orchestration types
# # ---------------------------

# Intent = str
# SCENARIOS: Dict[Intent, str] = {
#     "referral": "Refer a candidate for a role",
#     "status": "Get current status (employee or candidate)",
#     "appraisal": "Compute next appraisal eligibility",
#     "leaves": "Get leave balance",
#     "compensation": "CTC breakdown and monthly in-hand",
# }

# @dataclass
# class FlowIO:
#     """Carrier object passed between agents within a scenario flow."""
#     flow_id: str
#     intent: Intent
#     user_query: str
#     input_payload: Dict[str, Any] = field(default_factory=dict)
#     research_payload: Dict[str, Any] = field(default_factory=dict)
#     exec_payload: Dict[str, Any] = field(default_factory=dict)
#     review_payload: Dict[str, Any] = field(default_factory=dict)
#     synth_payload: Dict[str, Any] = field(default_factory=dict)

# @dataclass
# class TraceEvent:
#     flow_id: str
#     from_agent: str
#     to_agent: str
#     note: str
#     payload_out: Dict[str, Any]

# class Trace:
#     def __init__(self) -> None:
#         self.events: List[TraceEvent] = []

#     def push(self, flow_id: str, from_agent: str, to_agent: str, note: str, payload: Dict[str, Any]) -> None:
#         self.events.append(TraceEvent(flow_id, from_agent, to_agent, note, payload))

#     def print(self) -> None:
#         print("\n==================== TRACE (Step-by-step) ====================")
#         for e in self.events:
#             print(f"\n[Flow {e.flow_id}] {e.from_agent} → {e.to_agent} | {e.note}")
#             print(json.dumps(e.payload_out, indent=2, ensure_ascii=False))
#         print("\n==============================================================\n")


# # ---------------------------
# # NLU: intent + entity parser
# # ---------------------------

# class NLU:
#     """
#     Super-lightweight pattern matcher for the 5 intents and a primary entity: person name.
#     Handles multi-intent (mixed) utterances.
#     """

#     REF_PAT = re.compile(r"\b(refer|recommend|nominate)\b", re.I)
#     STATUS_PAT = re.compile(r"\b(status|stage|progress)\b", re.I)
#     APP_PAT = re.compile(r"\b(appraisal|hike|performance review|increment|promotion)\b", re.I)
#     LEAVE_PAT = re.compile(r"\b(leave|leaves|pto|vacation)\b", re.I)
#     CTC_PAT = re.compile(r"\b(ctc|compensation|salary|in-?hand|take home)\b", re.I)

#     ROLE_PAT = re.compile(r"\b(sde|software developer|software engineer|data analyst|hr manager)\b", re.I)

#     NAME_PAT = re.compile(r"\b(raju|rahul|aarav|rashi)\b", re.I)  # extend as needed

#     @classmethod
#     def parse(cls, text: str) -> List[Dict[str, Any]]:
#         intents: List[Intent] = []
#         lower = text.lower()

#         if cls.REF_PAT.search(lower):
#             intents.append("referral")
#         if cls.STATUS_PAT.search(lower):
#             intents.append("status")
#         if cls.APP_PAT.search(lower):
#             intents.append("appraisal")
#         if cls.LEAVE_PAT.search(lower):
#             intents.append("leaves")
#         if cls.CTC_PAT.search(lower):
#             intents.append("compensation")

#         # role (for referral)
#         role = None
#         m_role = cls.ROLE_PAT.search(lower)
#         if m_role:
#             role = m_role.group(0).upper().replace("SOFTWARE ENGINEER", "SDE")

#         # person name (primary entity)
#         person = None
#         m_name = cls.NAME_PAT.search(lower)
#         if m_name:
#             person = m_name.group(0).capitalize()

#         # if no intent detected, try heuristic defaults
#         if not intents:
#             # If only "refer" is implied via "recommend", etc., REF_PAT handles it; else default to status
#             intents = ["status"]

#         return [{"intent": i, "person": person, "role": role, "text": text} for i in intents]


# # ---------------------------
# # Agents
# # ---------------------------

# class Agent:
#     name = "Agent"
#     def run(self, ds: HRDataStore, io: FlowIO, trace: Trace) -> FlowIO:
#         raise NotImplementedError


# class Planner(Agent):
#     name = "Planner"
#     def run(self, ds: HRDataStore, io: FlowIO, trace: Trace) -> FlowIO:
#         # For each intent, produce a minimal plan
#         steps = {
#             "referral": ["Collect person & target role", "Check duplicates", "Create referral"],
#             "status": ["Identify person", "Determine employee vs candidate", "Fetch status"],
#             "appraisal": ["Get last appraisal & policy", "Compute next eligibility date"],
#             "leaves": ["Get leave balances", "Summarize totals by type"],
#             "compensation": ["Fetch CTC annual", "Compute monthly breakdown & in-hand"],
#         }
#         plan = steps.get(io.intent, ["Understand request"])
#         io.input_payload = {
#             "plan_steps": plan,
#             "assumptions": {
#                 "person_required": True,
#                 "role_optional": (io.intent == "referral"),
#             }
#         }
#         trace.push(io.flow_id, self.name, "Researcher",
#                    f"Planned {len(plan)} step(s) for intent={io.intent}",
#                    io.input_payload)
#         return io


# class Researcher(Agent):
#     name = "Researcher"
#     def run(self, ds: HRDataStore, io: FlowIO, trace: Trace) -> FlowIO:
#         person = io.input_payload.get("person") or None
#         # propagate entity if it exists in input text
#         # we’ll derive person/role from user_query via NLU again to be explicit
#         parsed = NLU.parse(io.user_query)
#         role = None
#         for p in parsed:
#             if p["intent"] == io.intent:
#                 person = p.get("person") or person
#                 role = p.get("role") or role

#         research: Dict[str, Any] = {"person": person, "intent": io.intent}
#         if io.intent == "referral":
#             research["target_role"] = role or "SDE"
#             research["existing_candidate"] = ds.get_candidate(person or "")
#             research["employee_collision"] = ds.get_employee(person or "")
#         elif io.intent == "status":
#             research["employee"] = ds.get_employee(person or "")
#             research["candidate"] = ds.get_candidate(person or "")
#         elif io.intent == "appraisal":
#             emp = ds.get_employee(person or "")
#             research["employee"] = emp
#             research["policy"] = ds.policies["appraisal_cycle_months"]
#             research["min_tenure_months"] = ds.policies["min_tenure_months"]
#         elif io.intent == "leaves":
#             emp = ds.get_employee(person or "")
#             research["employee"] = emp
#             research["leave_types"] = ds.policies["leave_types"]
#         elif io.intent == "compensation":
#             emp = ds.get_employee(person or "")
#             research["employee"] = emp
#             research["ctc_rules"] = ds.policies["ctc_rules"]
#         else:
#             research["note"] = "Unknown intent"

#         io.research_payload = research
#         trace.push(io.flow_id, self.name, "Executor",
#                    "Collected facts from datastore",
#                    io.research_payload)
#         return io


# class Executor(Agent):
#     name = "Executor"
#     def run(self, ds: HRDataStore, io: FlowIO, trace: Trace) -> FlowIO:
#         intent = io.intent
#         R = io.research_payload
#         out: Dict[str, Any] = {"intent": intent}

#         if intent == "referral":
#             person = R.get("person")
#             role = R.get("target_role", "SDE")
#             if not person:
#                 out["error"] = "Missing candidate name"
#             else:
#                 referral_result = ds.add_referral(candidate_name=person, role=role, referred_by="User")
#                 out.update(referral_result)
#         elif intent == "status":
#             emp, cand = R.get("employee"), R.get("candidate")
#             if emp:
#                 out["status_type"] = "employee"
#                 out["status"] = emp.get("current_status", "Unknown")
#                 out["details"] = {"employee_id": emp["employee_id"], "role": emp["role"], "manager": emp["manager"]}
#             elif cand:
#                 out["status_type"] = "candidate"
#                 out["status"] = cand.get("status", "Unknown")
#                 out["details"] = {"applied_role": cand.get("applied_role"), "referred_by": cand.get("referred_by")}
#             else:
#                 out["error"] = "No employee/candidate record found"
#         elif intent == "appraisal":
#             emp = R.get("employee")
#             if not emp:
#                 out["error"] = "Employee not found"
#             else:
#                 last = emp.get("last_appraisal_date") or emp.get("doj")
#                 cycle = R.get("policy", 12)
#                 last_dt = HRDataStore.parse_date(last)
#                 next_due = last_dt + timedelta(days=cycle * 30)  # rough month calc for demo
#                 min_tenure = R.get("min_tenure_months", 6)
#                 doj = HRDataStore.parse_date(emp["doj"])
#                 earliest_first = doj + timedelta(days=min_tenure * 30)
#                 out["last_appraisal_date"] = last
#                 out["next_due_date"] = max(next_due, earliest_first).strftime("%Y-%m-%d")
#                 out["reasoning"] = {
#                     "cycle_months": cycle,
#                     "min_tenure_months": min_tenure
#                 }
#         elif intent == "leaves":
#             emp = R.get("employee")
#             if not emp:
#                 out["error"] = "Employee not found"
#             else:
#                 out["leave_balance"] = emp["leave_balance"]
#                 out["total_leaves"] = sum(emp["leave_balance"].values())
#         elif intent == "compensation":
#             emp = R.get("employee")
#             rules = R.get("ctc_rules", {})
#             if not emp:
#                 out["error"] = "Employee not found"
#             else:
#                 annual_ctc = emp["ctc_annual_inr"]
#                 monthly_ctc = annual_ctc / 12.0
#                 basic = monthly_ctc * rules.get("basic_pct", 0.4)
#                 hra = basic * rules.get("hra_pct_of_basic", 0.4)
#                 special = monthly_ctc * rules.get("special_allowance_pct", 0.2)
#                 lta = basic * rules.get("lta_pct_of_basic", 0.1)
#                 employer_pf = basic * rules.get("employer_pf_pct_of_basic", 0.12)

#                 # deductions (employee side)
#                 epf_uncapped = basic * rules.get("employee_pf_pct_of_basic", 0.12)
#                 epf = min(epf_uncapped, rules.get("employee_pf_cap_monthly", 1800))
#                 prof_tax = rules.get("professional_tax_monthly", 200)
#                 # (Demo) no income tax calculation here
#                 net_inhand = monthly_ctc - epf - prof_tax

#                 out["ctc"] = {
#                     "annual_ctc": annual_ctc,
#                     "monthly_ctc": round(monthly_ctc, 2),
#                     "components_monthly": {
#                         "basic": round(basic, 2),
#                         "hra": round(hra, 2),
#                         "special_allowance": round(special, 2),
#                         "lta": round(lta, 2),
#                         "employer_pf": round(employer_pf, 2),
#                     },
#                     "deductions_monthly": {
#                         "employee_pf": round(epf, 2),
#                         "professional_tax": round(prof_tax, 2),
#                     },
#                     "estimated_inhand_monthly": round(net_inhand, 2),
#                 }
#         else:
#             out["note"] = "No executor for this intent"

#         io.exec_payload = out
#         trace.push(io.flow_id, self.name, "Reviewer",
#                    "Executed scenario-specific action",
#                    io.exec_payload)
#         return io


# class Reviewer(Agent):
#     name = "Reviewer"
#     def run(self, ds: HRDataStore, io: FlowIO, trace: Trace) -> FlowIO:
#         out = io.exec_payload.copy()
#         issues: List[str] = []

#         intent = io.intent
#         if "error" in out:
#             issues.append(out["error"])

#         if intent == "referral" and "candidate" in out:
#             cand = out["candidate"]
#             # validate missing fields
#             if "email" in cand.get("missing_fields", []):
#                 issues.append("Candidate email missing")
#             if "phone" in cand.get("missing_fields", []):
#                 issues.append("Candidate phone missing")
#             # duplicate check
#             if ds.get_employee(cand["name"]):
#                 issues.append("Candidate appears to be an existing employee — verify identity.")
#         elif intent == "status":
#             # nothing fancy; ensure type present
#             if "status_type" not in out:
#                 issues.append("Status not determined (employee/candidate).")
#         elif intent == "appraisal" and "next_due_date" in out:
#             # Ensure next due is not in the past (if so, bump to end of this month)
#             due = datetime.strptime(out["next_due_date"], "%Y-%m-%d").date()
#             today = date.today()
#             if due < today:
#                 last_day = date(today.year, today.month, 28) + timedelta(days=4)
#                 last_day = last_day - timedelta(days=last_day.day)
#                 out["next_due_date"] = last_day.strftime("%Y-%m-%d")
#                 issues.append("Next due date was in past; adjusted to current cycle end.")
#         elif intent == "leaves":
#             # no negative balances
#             for k, v in out.get("leave_balance", {}).items():
#                 if v < 0:
#                     issues.append(f"Negative leave balance detected for {k}.")
#         elif intent == "compensation" and "ctc" in out:
#             ctc = out["ctc"]
#             # sanity checks
#             m = ctc["monthly_ctc"]
#             comps = ctc["components_monthly"]
#             ded = ctc["deductions_monthly"]
#             # ensure sums are roughly aligned; no strict accounting here
#             approx_sum = sum(comps.values())
#             if approx_sum < m * 0.6 or approx_sum > m * 1.4:
#                 issues.append("Component allocation looks inconsistent with monthly CTC.")
#             if ded["employee_pf"] > 1800 + 1e-6:
#                 issues.append("Employee PF exceeds demo cap; corrected to cap.")
#                 ded["employee_pf"] = 1800.0
#                 ctc["estimated_inhand_monthly"] = round(m - ded["employee_pf"] - ded["professional_tax"], 2)
#                 out["ctc"]["deductions_monthly"] = ded

#         out["review_issues"] = issues
#         out["review_passed"] = (len(issues) == 0)
#         io.review_payload = out
#         trace.push(io.flow_id, self.name, "Synthesizer",
#                    f"Reviewed with {len(issues)} issue(s)",
#                    io.review_payload)
#         return io


# class Synthesizer(Agent):
#     name = "Synthesizer"
#     def run(self, ds: HRDataStore, io: FlowIO, trace: Trace) -> FlowIO:
#         R = io.review_payload
#         intent = io.intent
#         person = NLU.parse(io.user_query)[0].get("person") or "the employee/candidate"
#         msg = ""

#         if "error" in R:
#             msg = f"[{intent.upper()}] Error: {R['error']}."
#         elif intent == "referral":
#             cand = R.get("candidate", {})
#             role = cand.get("applied_role", "N/A")
#             msg = (f"Referral created for **{cand.get('name','(unknown)')}** → **{role}**. "
#                    f"Missing fields: {', '.join(cand.get('missing_fields', [])) or 'none'}.")
#         elif intent == "status":
#             if R.get("status_type") == "employee":
#                 msg = (f"{person}'s status: **{R.get('status','Unknown')}**. "
#                        f"Role: {R.get('details',{}).get('role')}, "
#                        f"Manager: {R.get('details',{}).get('manager')}.")
#             elif R.get("status_type") == "candidate":
#                 msg = (f"{person} is a candidate. Pipeline status: **{R.get('status','Unknown')}** "
#                        f"for role {R.get('details',{}).get('applied_role')}.")
#             else:
#                 msg = "No status found."
#         elif intent == "appraisal":
#             msg = (f"Next appraisal due for {person}: **{R.get('next_due_date','N/A')}** "
#                    f"(cycle={R.get('reasoning',{}).get('cycle_months','?')} months).")
#         elif intent == "leaves":
#             bal = R.get("leave_balance", {})
#             msg = (f"Leave balance for {person}: " +
#                    ", ".join(f"{k}={v}" for k, v in bal.items()) +
#                    f" (Total={R.get('total_leaves',0)}).")
#         elif intent == "compensation":
#             ctc = R.get("ctc", {})
#             inhand = ctc.get("estimated_inhand_monthly", "N/A")
#             msg = (f"CTC breakdown available. Estimated **in‑hand/month** for {person}: "
#                    f"₹{inhand:,}.")
#         else:
#             msg = "Processed."

#         io.synth_payload = {"message": msg}
#         trace.push(io.flow_id, self.name, "End", "Synthesized final message", io.synth_payload)
#         return io


# # ---------------------------
# # Orchestrator
# # ---------------------------

# class Orchestrator:
#     def __init__(self, ds: HRDataStore):
#         self.ds = ds
#         self.planner = Planner()
#         self.researcher = Researcher()
#         self.executor = Executor()
#         self.reviewer = Reviewer()
#         self.synthesizer = Synthesizer()

#     def run(self, user_text: str) -> Dict[str, Any]:
#         intents = NLU.parse(user_text)

#         # Build one flow per intent
#         trace = Trace()
#         flows: List[FlowIO] = []
#         for idx, it in enumerate(intents, start=1):
#             fid = f"{idx:02d}:{it['intent']}"
#             io = FlowIO(flow_id=fid, intent=it["intent"], user_query=user_text)
#             # seed person/role for transparency
#             io.input_payload["person"] = it.get("person")
#             io.input_payload["role"] = it.get("role")
#             # pass through the pipeline
#             io = self.planner.run(self.ds, io, trace)
#             io = self.researcher.run(self.ds, io, trace)
#             io = self.executor.run(self.ds, io, trace)
#             io = self.reviewer.run(self.ds, io, trace)
#             io = self.synthesizer.run(self.ds, io, trace)
#             flows.append(io)

#         # Combined synthesis
#         final_messages = [f.synth_payload.get("message","") for f in flows]
#         out = {
#             "query": user_text,
#             "flows": [
#                 {
#                     "flow_id": f.flow_id,
#                     "intent": f.intent,
#                     "planner": f.input_payload,
#                     "researcher": f.research_payload,
#                     "executor": f.exec_payload,
#                     "reviewer": f.review_payload,
#                     "synthesizer": f.synth_payload,
#                 } for f in flows
#             ],
#             "final_answer": "\n".join(final_messages)
#         }
#         # Print a readable trace too
#         trace.print()
#         return out


# # ---------------------------
# # CLI demo
# # ---------------------------

# def run_demo():
#     ds = HRDataStore()
#     orch = Orchestrator(ds)

#     samples = [
#         'Refer Raju for SDE.',
#         'What is the current status for Raju?',
#         'When can Raju get appraisal?',
#         'How many leaves are left for Raju?',
#         'What is CTC breakdown and in-hand for Raju?',
#         # Mixed scenario example (optional):
#         'Refer Raju for SDE and also tell me his leave balance and CTC in-hand.'
#     ]

#     for i, q in enumerate(samples, 1):
#         print("="*80)
#         print(f"INPUT {i}: {q}")
#         result = orch.run(q)
#         print("\n--- SYNTHESIZED ANSWER ---")
#         print(result["final_answer"])
#         print("\n--- PER-FLOW JSON OUTPUT (compact) ---")
#         print(json.dumps(result["flows"], indent=2, ensure_ascii=False))

# if __name__ == "__main__":
#     if len(sys.argv) > 1:
#         # Free-form input from CLI
#         query = " ".join(sys.argv[1:])
#         ds = HRDataStore()
#         orch = Orchestrator(ds)
#         out = orch.run(query)
#         print(out["final_answer"])
#         print(json.dumps(out["flows"], indent=2, ensure_ascii=False))
#     else:
#         run_demo()



import google.generativeai as genai

# 🔑 Replace with YOUR actual Gemini API key from AI Studio
genai.configure(api_key="AIzaSyAfu7qOrJwRA5uKmIgxekNUoC_YPWDLOtk")

model = genai.GenerativeModel("gemini-3-flash-preview")

response = model.generate_content("Say: 'Gemini API connected successfully!'")

print(response.text)
