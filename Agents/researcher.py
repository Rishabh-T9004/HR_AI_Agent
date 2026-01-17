
# C:/HR_AIAgent/Agents/researcher.py

import json
import os
import re
from typing import Optional, Dict, Any, List, Tuple

DATA_FILE = "data.json"
POLICIES_DIR = "policies"   


class Researcher:
    """
    Researcher agent:
      - Fetches employee data from JSON store.
      - Retrieves HR policy text from multiple files and returns relevant citations/sections for general queries.
    """

    # ----------------- Employee (JSON) -----------------

    def _ensure_db(self) -> Dict[str, Any]:
        if not os.path.exists(DATA_FILE):
            with open(DATA_FILE, "w", encoding="utf-8") as f:
                json.dump({"employees": {}, "interviewers": []}, f, indent=4)
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)

    def fetch_employee(self, name: Optional[str]) -> Optional[Dict[str, Any]]:
        if not name:
            return None
        db = self._ensure_db()
        return db.get("employees", {}).get(name.capitalize())

    # ----------------- Policies (multi-doc text + heuristics) -----------------

    def _list_policy_files(self) -> List[str]:
        """List all .txt policy files under POLICIES_DIR."""
        if not os.path.isdir(POLICIES_DIR):
            return []
        return [os.path.join(POLICIES_DIR, fn) for fn in os.listdir(POLICIES_DIR) if fn.lower().endswith(".txt")]

    def _load_policy_text(self, path: str) -> str:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return f.read()
        except Exception:
            return ""

    def _index_sections(self, text: str) -> Dict[str, int]:
        """
        Build {section_id: start_line_index}. Section IDs are lines starting with '§X.Y'.
        If none found, create a synthetic '§1.0' at top.
        """
        lines = text.splitlines()
        index_map: Dict[str, int] = {}
        for idx, line in enumerate(lines):
            m = re.match(r"^\s*(§\d+\.\d+)\b", line.strip())
            if m:
                index_map[m.group(1)] = idx
        if not index_map:
            index_map["§1.0"] = 0
        return index_map

    def _extract_section_block(self, text: str, index_map: Dict[str, int], section: str) -> str:
        """
        Extract the text lines under a requested section marker until the next section marker (or EOF).
        """
        lines = text.splitlines()
        if section not in index_map:
            return ""
        start = index_map[section]
        subsequent = [i for k, i in index_map.items() if i > start]
        end = min(subsequent) if subsequent else len(lines)
        block = "\n".join(lines[start:end]).strip()
        return block

    def _keyword_buckets(self, query: str) -> Dict[str, List[str]]:
        """
        Very lightweight keyword → file preference hints.
        Returns a dict of buckets with keyword matches to guide file selection.
        """
        low = (query or "").lower()
        buckets: Dict[str, List[str]] = {
            "appraisal": ["appraisal.txt"],
            "leaves": ["leaves.txt"],
            "ctc": ["ctc.txt", "compensation.txt"],
            "referral": ["referral.txt"],
            "hiring": ["hiring.txt", "interviews.txt"],
            "onboarding": ["onboarding.txt", "lifecycle.txt", "notice_period.txt"],
            "attendance": ["attendance.txt", "conduct.txt"],
            "conduct": ["conduct.txt"],
        }

        match_files: List[str] = []
        if any(k in low for k in ["appraisal", "review", "hike", "performance", "promotion"]):
            match_files += buckets["appraisal"]
        if any(k in low for k in ["leave", "leaves", "pto", "vacation", "holiday"]):
            match_files += buckets["leaves"]
        if any(k in low for k in ["ctc", "salary", "in-hand", "in hand", "compensation", "payroll", "package"]):
            match_files += buckets["ctc"]
        if any(k in low for k in ["refer", "referral"]):
            match_files += buckets["referral"]
        if any(k in low for k in ["interview", "hiring", "schedule", "technical", "hr round"]):
            match_files += buckets["hiring"]
        if any(k in low for k in ["onboard", "onboarded", "joining", "probation", "confirm", "confirmation", "notice"]):
            match_files += buckets["onboarding"]
        if any(k in low for k in ["attendance", "working hours", "hours"]):
            match_files += buckets["attendance"]
        if "conduct" in low:
            match_files += buckets["conduct"]

        # Deduplicate while preserving order
        seen = set()
        ordered = [m for m in match_files if (m not in seen and not seen.add(m))]
        return {"preferred": ordered}

    def get_policy_answer_with_citations(self, query_text: str, max_snippets: int = 2) -> Dict[str, Any]:
        """
        Reads all ./policies/*.txt files, searches for relevant sections,
        and returns excerpts + citations like "leaves.txt §3.1".
        """
        all_files = self._list_policy_files()
        if not all_files:
            # Fallback to legacy hr_policy.txt if present
            legacy = "hr_policy.txt"
            if os.path.exists(legacy):
                all_files = [legacy]
            else:
                return {"policy_excerpts": {}, "citations": [], "top_snippets": ""}

        # Prefer matching files based on query keywords
        buckets = self._keyword_buckets(query_text)
        preferred = buckets.get("preferred", [])
        # Map preferred simple names to absolute paths if present
        preferred_paths: List[str] = []
        simple_name_to_path = {os.path.basename(p).lower(): p for p in all_files}
        for p in preferred:
            if p.lower() in simple_name_to_path:
                preferred_paths.append(simple_name_to_path[p.lower()])

        # Build the candidate file list: preferred first, then remaining
        remaining = [p for p in all_files if p not in preferred_paths]
        candidate_files = preferred_paths + remaining

        # Search per file → per section
        hits: List[Tuple[str, str, str]] = []  # (file_name, section_id, block_text)
        qlow = (query_text or "").lower()

        for path in candidate_files:
            text = self._load_policy_text(path)
            if not text.strip():
                continue
            index_map = self._index_sections(text)
            file_name = os.path.basename(path)

            # If there are sections, pick those that contain keyword tokens; else take the first section
            section_ids = list(index_map.keys())
            found_any = False
            for sec in section_ids:
                block = self._extract_section_block(text, index_map, sec)
                blow = block.lower()
                # Simple contains check; can be improved if needed
                if any(k in blow for k in [
                    "appraisal", "review", "hike", "promotion", "performance",
                    "leave", "pto", "vacation", "holiday",
                    "ctc", "salary", "compensation", "payroll", "in-hand", "package",
                    "refer", "referral",
                    "interview", "technical", "hr round", "schedule", "hiring",
                    "onboard", "joining", "probation", "confirmation", "notice",
                    "attendance", "working hours", "conduct"
                ]) and any(k in blow for k in qlow.split()):
                    hits.append((file_name, sec, block))
                    found_any = True

            # If nothing matched in this file, add the first section as a weak fallback
            if not found_any:
                first_sec = section_ids[0]
                block = self._extract_section_block(text, index_map, first_sec)
                if block:
                    hits.append((file_name, first_sec, block))

        # De-duplicate citations while preserving order
        citations: List[str] = []
        excerpts: Dict[str, str] = {}
        seen = set()
        for fn, sec, blk in hits:
            key = f"{fn} {sec}"
            if key not in seen:
                seen.add(key)
                citations.append(key)          # e.g., "leaves.txt §3.1"
                excerpts[key] = blk

        # Prepare compact top_snippets for synthesizer
        top_keys = list(excerpts.keys())[:max_snippets]
        top_snippets = "\n\n".join(excerpts[k] for k in top_keys) if top_keys else ""

        return {
            "policy_excerpts": excerpts,  # {"leaves.txt §3.1": "...", ...}
            "citations": citations,       # ["leaves.txt §3.1", "hiring.txt §2.2", ...]
            "top_snippets": top_snippets
        }
