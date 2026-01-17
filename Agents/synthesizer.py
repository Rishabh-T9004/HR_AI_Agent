
# C:/HR_AIAgent/Agents/synthesizer.py

import json
from typing import Dict, Any, Tuple, Optional
from gemini_client import ask_gemini

def _last_reviewer_block(logs: list) -> Optional[Dict[str, Any]]:
    """Extract the last reviewer result from logs to show verification details."""
    for entry in reversed(logs):
        if "reviewer" in entry:
            return entry.get("reviewer")
    return None


class Synthesizer:
    """
    Synthesizer agent:
      - Creates the final user-facing response (polished).
      - For general policy queries, appends citations.
      - Adds a 'Verification' section based on the Reviewer output.
    """

    def _format_status_with_interviews(self, emp: Dict[str, Any]) -> str:
        """Explain status plus interview context (scheduled/completed)."""
        name = emp.get("name", "Employee")
        status = emp.get("status", "Unknown")
        lines = [f"The current status for **{name}** is **{status}**."]

        interviews = emp.get("interviews", [])
        if interviews:
            # Find next scheduled and last completed
            next_sched = [iv for iv in interviews if iv.get("status") == "Scheduled"]
            last_done = [iv for iv in interviews if iv.get("status") == "Completed"]
            if next_sched:
                iv = next_sched[-1]
                lines.append(
                    f"Next interview: **{iv.get('type')}** with **{iv.get('interviewer','TBD')}** "
                    f"from **{iv.get('start_ts')}** to **{iv.get('end_ts')}**."
                )
            if last_done:
                iv = last_done[-1]
                lines.append(
                    f"Last completed interview: **{iv.get('type')}** — **{iv.get('result','N/A')}**."
                )
        else:
            lines.append("No interviews are scheduled or completed yet.")

        return "\n".join(lines)

    def _format_employee_answer(self, task: str, emp: Dict[str, Any]) -> str:
        name = emp.get("name", "Employee")
        if task == "check_status":
            return self._format_status_with_interviews(emp)

        if task == "check_appraisal":
            return f"**{name}** is next eligible/appraised on **{emp.get('next_appraisal', 'N/A')}**."

        if task == "check_leaves":
            return f"**{name}** has **{emp.get('leaves_left', 'N/A')}** leaves remaining."

        if task == "check_ctc":
            c = emp.get("ctc", {})
            return (
                f"CTC Breakdown for **{name}**:\n"
                f"- Base: ₹{c.get('base', 'N/A')}\n"
                f"- Bonus: ₹{c.get('bonus', 'N/A')}\n"
                f"- Monthly In-hand: ₹{c.get('in_hand', 'N/A')}"
            )

        if task == "add_employee":
            msg = (
                f"Candidate **{name}** referred for **{emp.get('role','')}**.\n"
                f"📩 Aptitude email sent.\n"
                f"📌 Current status: **{emp.get('status','Aptitude Pending')}**"
            )
            return msg

        # Generic fallback
        return "Completed."

    def _llm_polish(self, instruction: str, payload: Dict[str, Any], logs: list) -> str:
        """
        Asks Gemini to polish the final answer and include a concise agent summary.
        Falls back to a simple template if LLM isn't cooperative.
        """
        prompt = f"""
You are the SYNTHESIZER agent in an HR multi-agent system.
Craft a clear final answer for the user and then a short bullet list summarizing what each agent did.
Be concise.

Instruction/Intent:
{instruction}

Payload:
{json.dumps(payload, indent=2)}

Agent Logs:
{json.dumps(logs, indent=2)}

Return plain text (no code fences).
"""
        try:
            text = ask_gemini(prompt)
            if isinstance(text, str) and text.strip():
                return text.strip()
        except Exception:
            pass

        # Fallback minimal formatting
        return (
            "1) Final Answer:\n"
            f"{payload.get('answer','Done')}\n\n"
            "2) Agent Summary:\n"
            "- Planner: determined task and entities.\n"
            "- Researcher/Executor: performed data operations.\n"
            "- Reviewer: validated outputs.\n"
            "- Synthesizer: generated final response."
        )

    def _append_verification(self, message: str, logs: list) -> str:
        """Add a 'Verification' section from the last reviewer result if present."""
        r = _last_reviewer_block(logs)
        if not r:
            return message
        parts = [message, "\n\n**Verification**:"]
        if r.get("validated"):
            parts.append("✓ Validation passed.")
        if r.get("method"):
            parts.append(f"- Method: {r['method']}")
        if r.get("explanation"):
            parts.append(f"- Explanation: {r['explanation']}")
        checks = r.get("checks")
        if checks:
            # Keep it short (top 2–3 checks)
            shown = checks[:3]
            parts.append(f"- Checks: {', '.join(shown)}" + (" ..." if len(checks) > 3 else ""))
        if "error" in r:
            parts.append(f"⚠ Validation error: {r['error']}")
        return "\n".join(parts)

    def respond(
        self,
        task: str,
        data: Dict[str, Any],
        logs: list,
        user_input: Optional[str] = None
    ) -> Tuple[str, list]:
        """
        Returns (final_message, logs)
        """
        # Handle explicit errors passed in
        if "error" in data:
            msg = f"Unable to complete the request: {data['error']}"
            return self._append_verification(msg, logs), logs

        # Employee tasks → deterministic content, then LLM polish
        if task in {"add_employee", "check_status", "check_appraisal", "check_leaves", "check_ctc"}:
            emp = data.get("employee", data)
            final_answer = self._format_employee_answer(task, emp)
            polish_payload = {"answer": final_answer, "task": task}
            polished = self._llm_polish("Polish the employee-specific answer.", polish_payload, logs)
            return self._append_verification(polished, logs), logs

        # General policy tasks → include citations (prefer top_snippets if available)
        if task in {"general_hr_appraisal", "general_hr_leaves", "general_hr_ctc", "general_hr_policy"}:
            citations = data.get("citations", [])
            # Prefer a compact snippet if provided by Researcher
            snippet = data.get("top_snippets")
            if not snippet:
                excerpts = data.get("policy_excerpts", {})
                used_keys = list(excerpts.keys())[:2]
                snippet_parts = [excerpts[k] for k in used_keys]
                snippet = "\n\n".join(snippet_parts) if snippet_parts else "Refer to HR policy."

            base_answer = f"{snippet}\n\n(Source: {', '.join(citations)})" if citations else snippet
            polish_payload = {"answer": base_answer, "task": task, "citations": citations}
            polished = self._llm_polish(
                instruction=f"Provide a grounded policy answer and keep citations. User asked: {user_input}",
                payload=polish_payload,
                logs=logs
            )
            return self._append_verification(polished, logs), logs

        # Unknown
        unknown_msg = "I couldn't classify your request. Could you rephrase or provide more details?"
        return unknown_msg, logs
