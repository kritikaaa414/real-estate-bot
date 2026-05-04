import random
import time
import uuid
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import google.generativeai as genai

from src.database import query_listings
from src.tutor_logic import create_fallback_question, extract_section

CURRENT_MODEL = "gemini-2.5-flash"


@dataclass
class AgentStep:
    name: str
    details: str
    duration_ms: int


class RealEstateAgenticTutor:
    """Agentic tutor pipeline with simple observability data."""

    def __init__(self, api_key: str):
        self.api_key = api_key
        self.trace: List[AgentStep] = []
        self.fallback_used = False
        genai.configure(api_key=api_key)
        self.model = genai.GenerativeModel(CURRENT_MODEL)

    def _timed_step(self, name: str, fn):
        started = time.perf_counter()
        result = fn()
        duration_ms = int((time.perf_counter() - started) * 1000)
        self.trace.append(AgentStep(name=name, details=result.get("details", ""), duration_ms=duration_ms))
        return result

    def run(self, requested_type: Optional[str] = None) -> Dict[str, Any]:
        request_id = str(uuid.uuid4())
        pipeline_start = time.perf_counter()

        def planner():
            q_type = requested_type or random.choice(["comparative", "calculation"])
            return {"question_type": q_type, "details": f"Selected `{q_type}` strategy."}

        plan = self._timed_step("planner", planner)
        question_type = plan["question_type"]

        def retriever():
            query = (
                "zoning and comparative property scenarios"
                if question_type == "comparative"
                else "real estate calculations with property numbers"
            )
            context = query_listings(query_text=query, api_key=self.api_key, num_results=3)
            if not context:
                context = "No listing context available."
            return {"context": context, "details": "Fetched listing context from vector DB."}

        retrieval = self._timed_step("retriever", retriever)
        context = retrieval["context"]

        def generator():
            if question_type == "comparative":
                prompt = f"""
You are a real estate instructor.
Use this context only:
{context}

Return:
QUESTION:
[with A) B) C) D)]
ANSWER:
[A/B/C/D]
OBJECTIVES:
[comma separated]
"""
            else:
                prompt = f"""
You are a real estate instructor.
Use this context only:
{context}

Return:
QUESTION:
[with A) B) C) D)]
ANSWER:
[A/B/C/D]
OBJECTIVES:
[comma separated]
SOLUTION:
[step-by-step]
"""
            response = self.model.generate_content(prompt)
            text = response.text if response and response.text else ""
            return {"raw": text, "details": "Generated candidate question."}

        generated = self._timed_step("generator", generator)

        def critic():
            text = generated["raw"]
            question = extract_section(text, "QUESTION:", "ANSWER:").strip()
            answer = extract_section(text, "ANSWER:", "OBJECTIVES:").strip().upper()
            objectives = extract_section(text, "OBJECTIVES:", "SOLUTION:").strip()
            solution = extract_section(text, "SOLUTION:", None).strip()

            valid_structure = bool(question) and all(opt in question for opt in ["A)", "B)", "C)", "D)"])
            valid_answer = answer in {"A", "B", "C", "D"}
            confidence = 0.9 if (valid_structure and valid_answer) else 0.55

            if not valid_structure or not valid_answer:
                self.fallback_used = True
                fb_q, fb_a, fb_o, _ctx, fb_sol, _typ = create_fallback_question(question_type)
                return {
                    "question": fb_q,
                    "answer": fb_a,
                    "objectives": fb_o,
                    "solution": fb_sol,
                    "confidence": confidence,
                    "details": "Validation failed; fallback used.",
                }

            if question_type == "calculation" and not solution:
                solution = "Use the formula from the values in the question and solve step by step."

            return {
                "question": question,
                "answer": answer,
                "objectives": objectives or "Real Estate Fundamentals",
                "solution": solution,
                "confidence": confidence,
                "details": "Question passed validation checks.",
            }

        final = self._timed_step("critic", critic)

        total_ms = int((time.perf_counter() - pipeline_start) * 1000)
        return {
            "request_id": request_id,
            "question_type": question_type,
            "context_used": context,
            "question": final["question"],
            "answer": final["answer"],
            "objectives": final["objectives"],
            "solution": final["solution"],
            "confidence": final["confidence"],
            "fallback_used": self.fallback_used,
            "trace": [step.__dict__ for step in self.trace],
            "pipeline_duration_ms": total_ms,
        }
