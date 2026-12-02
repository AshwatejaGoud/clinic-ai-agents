"""Clinic Ops agent: the staff-facing assistant.

Staff ask questions in plain English ("How many no-shows this week?") and it writes SQL
(text-to-SQL) against a read-only, per-clinic sandbox, or creates tasks for the team.
"""
import re
from datetime import date

from app.agents.base import ChatAgent
from app.tools import INSIGHT_SCHEMA_TEXT, ToolContext

MOCK_QUERIES = [
    (("claim", "insurance"),
     "SELECT insurer, COUNT(*) AS claims, SUM(amount) AS total_rs FROM my_claims GROUP BY insurer"),
    (("revenue", "earn", "money"),
     "SELECT b.service, COUNT(*) AS visits, SUM(s.price) AS revenue_rs FROM my_bookings b JOIN my_services s "
     "ON s.name = b.service WHERE b.status IN ('confirmed','completed') GROUP BY b.service ORDER BY revenue_rs DESC"),
    (("no-show", "no show", "noshow"),
     "SELECT COUNT(*) AS no_shows FROM my_bookings WHERE status = 'no_show'"),
    (("lead", "ads", "source"),
     "SELECT source, COUNT(*) AS leads, SUM(CASE WHEN status = 'booked' THEN 1 ELSE 0 END) AS booked "
     "FROM my_leads GROUP BY source ORDER BY leads DESC"),
    (("gap", "free", "empty", "occupancy", "utilis", "utiliz"),
     "SELECT date(start_time) AS day, SUM(is_booked) AS booked, COUNT(*) AS total, "
     "ROUND(100.0 * SUM(is_booked) / COUNT(*), 1) AS occupancy_pct FROM my_slots GROUP BY day ORDER BY day LIMIT 7"),
    (("feedback", "rating", "review"),
     "SELECT ROUND(AVG(rating), 2) AS avg_rating, COUNT(*) AS responses, "
     "SUM(CASE WHEN rating <= 3 THEN 1 ELSE 0 END) AS unhappy FROM my_feedback"),
    (("busiest", "doctor"),
     "SELECT doctor, COUNT(*) AS bookings, RANK() OVER (ORDER BY COUNT(*) DESC) AS rank FROM my_bookings "
     "WHERE status != 'cancelled' GROUP BY doctor"),
    (("recall", "due"),
     "SELECT name, recall_due, preferred_channel FROM my_patients WHERE recall_due <= date('now', '+7 day') "
     "AND opted_out = 0 ORDER BY recall_due"),
    (("task",),
     "SELECT title, assignee, priority, created_by FROM my_tasks WHERE status = 'open' ORDER BY id DESC"),
    (("today", "appointment", "schedule"),
     "SELECT substr(start_time, 12, 5) AS time, patient, service, doctor, status FROM my_bookings "
     "WHERE date(start_time) = date('now', 'localtime') ORDER BY start_time"),
]


class ClinicOpsAgent(ChatAgent):
    name = "clinic_ops"
    label = "Clinic Ops"
    tool_names = ["run_readonly_sql", "create_team_task"]

    def system_prompt(self, ctx: ToolContext, clinic: dict) -> str:
        return (f"You are the operations assistant for {clinic['name']}'s staff. For data questions write ONE "
                "SQLite SELECT and run it with run_readonly_sql, then explain the result briefly with the numbers. "
                "If the query errors, fix it and retry once. To assign work use create_team_task.\n"
                + INSIGHT_SCHEMA_TEXT.format(today=date.today().isoformat()))

    def mock_run(self, message, ctx, clinic, history):
        text = message.lower()
        m = re.match(r"(?:create (?:a )?task|remind\w*|task)[:\s]+(.+)", text)
        if m:
            result = self.use_tool("create_team_task", {"title": m.group(1).strip().capitalize()}, ctx)
            return f"Task #{result['task_id']} created for the front office."
        sql = next((q for keys, q in MOCK_QUERIES if any(k in text for k in keys)), MOCK_QUERIES[-1][1])
        result = self.use_tool("run_readonly_sql", {"query": sql}, ctx)
        if "error" in result:
            return result["error"]
        if not result["rows"]:
            return "No matching data right now."
        cols = result["columns"]
        rows = "\n".join(" | ".join(str(r[c]) for c in cols) for r in result["rows"])
        return f"{' | '.join(cols)}\n{rows}"


clinic_ops_agent = ClinicOpsAgent()
