"""Question bank for the onboarding work-style assessment."""

from __future__ import annotations

from .models import AssessmentQuestion


QUESTION_BANK: tuple[AssessmentQuestion, ...] = (
    AssessmentQuestion(
        id="q1",
        dimension="collaboration",
        text="When my work depends on several people, I prefer aligning early rather than waiting until my part is nearly complete.",
    ),
    AssessmentQuestion(
        id="q2",
        dimension="collaboration",
        text="If my responsibilities are already clear, I prefer to work independently and keep coordination to a minimum.",
        reverse_scored=True,
    ),
    AssessmentQuestion(
        id="q3",
        dimension="collaboration",
        text="When my work could delay someone else, I proactively share updates before it becomes a blocker.",
    ),
    AssessmentQuestion(
        id="q4",
        dimension="meeting_comfort",
        text="When requirements are unclear, a live discussion usually helps me unblock faster than waiting on written updates.",
    ),
    AssessmentQuestion(
        id="q5",
        dimension="meeting_comfort",
        text="A week with several recurring meetings usually leaves me with too little time for productive execution.",
        reverse_scored=True,
    ),
    AssessmentQuestion(
        id="q6",
        dimension="meeting_comfort",
        text="In a live meeting, I am comfortable explaining progress, tradeoffs, and risks even when others challenge my approach.",
    ),
    AssessmentQuestion(
        id="q7",
        dimension="async_preference",
        text="For non-urgent coordination, I prefer sharing written updates that teammates can review on their own time.",
    ),
    AssessmentQuestion(
        id="q8",
        dimension="async_preference",
        text="Even for straightforward updates, I would usually rather jump on a quick call than document the key points in writing.",
        reverse_scored=True,
    ),
    AssessmentQuestion(
        id="q9",
        dimension="async_preference",
        text="After a discussion, I rely on written decisions and action items to stay aligned over time.",
    ),
    AssessmentQuestion(
        id="q10",
        dimension="structure_preference",
        text="I perform best when priorities, deadlines, and success criteria are defined before execution starts.",
    ),
    AssessmentQuestion(
        id="q11",
        dimension="structure_preference",
        text="I enjoy working in environments where priorities shift quickly and the plan is expected to evolve as we go.",
        reverse_scored=True,
    ),
    AssessmentQuestion(
        id="q12",
        dimension="structure_preference",
        text="Before starting a task, I prefer having a clear process, scope, or checklist to work from.",
    ),
    AssessmentQuestion(
        id="q13",
        dimension="ownership",
        text="I am comfortable being directly accountable for the outcome of a deliverable, not just for completing my assigned part.",
    ),
    AssessmentQuestion(
        id="q14",
        dimension="ownership",
        text="I prefer work where direction, tradeoffs, and final decisions are mostly handled by someone else.",
        reverse_scored=True,
    ),
    AssessmentQuestion(
        id="q15",
        dimension="ownership",
        text="When I notice an important gap in my area, I tend to take initiative to address it without waiting to be asked.",
    ),
    AssessmentQuestion(
        id="q16",
        dimension="deep_focus",
        text="My highest-quality work usually depends on uninterrupted blocks of time for concentrated thinking.",
    ),
    AssessmentQuestion(
        id="q17",
        dimension="deep_focus",
        text="Frequent switching across messages, meetings, and tasks usually has little effect on the quality of my output.",
        reverse_scored=True,
    ),
    AssessmentQuestion(
        id="q18",
        dimension="deep_focus",
        text="I prefer to cluster meetings and ad-hoc requests so the remaining time can be used for focused work.",
    ),
    AssessmentQuestion(
        id="q19",
        dimension="ambiguity_tolerance",
        text="When a task begins with incomplete requirements, I can still make useful progress without waiting for full clarity.",
    ),
    AssessmentQuestion(
        id="q20",
        dimension="ambiguity_tolerance",
        text="If priorities are not fully defined, I usually prefer to pause until the scope is clarified.",
        reverse_scored=True,
    ),
    AssessmentQuestion(
        id="q21",
        dimension="ambiguity_tolerance",
        text="In early-stage work, I am comfortable testing assumptions and refining the approach as new information appears.",
    ),
    AssessmentQuestion(
        id="q22",
        dimension="feedback_receptiveness",
        text="When I receive constructive feedback, I usually adapt my approach without taking it personally.",
    ),
    AssessmentQuestion(
        id="q23",
        dimension="feedback_receptiveness",
        text="If my work is challenged, I tend to stick with my original approach unless the issue is very serious.",
        reverse_scored=True,
    ),
    AssessmentQuestion(
        id="q24",
        dimension="feedback_receptiveness",
        text="I find fast iteration easier when feedback is direct and specific.",
    ),
    AssessmentQuestion(
        id="q25",
        dimension="conflict_handling",
        text="When I disagree with a decision that affects the work, I usually raise the issue early and directly.",
    ),
    AssessmentQuestion(
        id="q26",
        dimension="conflict_handling",
        text="I often avoid surfacing disagreement unless someone asks me directly.",
        reverse_scored=True,
    ),
    AssessmentQuestion(
        id="q27",
        dimension="conflict_handling",
        text="I can discuss tradeoffs firmly while still keeping the conversation constructive.",
    ),
    AssessmentQuestion(
        id="q28",
        dimension="autonomy_preference",
        text="I work best when I have discretion over how to approach the task once goals are clear.",
    ),
    AssessmentQuestion(
        id="q29",
        dimension="autonomy_preference",
        text="I prefer close direction on day-to-day execution, even after expectations are clear.",
        reverse_scored=True,
    ),
    AssessmentQuestion(
        id="q30",
        dimension="autonomy_preference",
        text="I am comfortable making routine execution decisions without checking in at every step.",
    ),
    AssessmentQuestion(
        id="q31",
        dimension="pace_preference",
        text="I am energized by fast-moving work cycles with frequent deadlines and visible progress.",
    ),
    AssessmentQuestion(
        id="q32",
        dimension="pace_preference",
        text="I usually do better with a steadier pace than with repeated short-turnaround cycles.",
        reverse_scored=True,
    ),
    AssessmentQuestion(
        id="q33",
        dimension="pace_preference",
        text="When priorities shift quickly, I can usually reorient without losing momentum.",
    ),
)
