# Constella

**Automated Project Management System & Skill Enhancer**

Constella is an AI-driven, multi-agent system designed to minimize **Chronic Relative Underperformance (CRU)** and **Talent Stagnation** by automating every phase of the project management lifecycle — from skill discovery to team building, execution monitoring, and reporting.

---

## Table of Contents

- [Overview](#overview)
- [The Problem](#the-problem)
- [System Architecture](#system-architecture)
- [Tech Stack](#tech-stack)
- [AI Agents](#ai-agents)
- [Features](#features)
- [Comparison with Existing Tools](#comparison-with-existing-tools)
- [Team](#team)
- [References](#references)

---

## Overview

Management systems play a vital role in organizing work, coordinating teams, and supporting effective decision-making. With the rapid growth of AI, these systems are becoming smarter and more adaptive.

The objective of this project is to minimize **Chronic Relative Underperformance (CRU)** by introducing an AI-driven, multi-agent system that automates all phases of the project lifecycle:

1. Initiation
2. Planning
3. Execution
4. Monitoring
5. Closure

## The Problem

- **Chronic Relative Underperformance (CRU):** Employees perform below their potential.
- **Talent Stagnation:** Arises when skills go unnoticed and underdeveloped.

## System Architecture

Constella follows a layered architecture:

```
Presentation Layer
   └── Agentic System
Business Layer
   ├── API (Api Gateway, Authentication, Orchestrator)
   ├── AI
   │     ├── MCP Server (Project Insights Tool, Learning & Development Tool,
   │     │                 Team Optimization Tool, Skills Intelligence Tool)
   │     └── Agents (Skill Extractor, Task Finder, Project Analyzer,
   │                  Real Time Coach, Learning Coach, Team Builder,
   │                  Timeline Reviewer, Alerting Agent, Report Generator)
   └── Business Rules (Validation)
Data Layer
   └── Data Warehouse, Operational Data
```

### Why LangGraph (instead of CrewAI)?
- Step-based and state-driven
- More control over execution flow
- Better for validation loops
- Easier debugging and maintenance

### Why LLMs (instead of traditional ML)?
- **Unmatched Versatility:** A single model handles diverse tasks simultaneously
- **Instant Application:** Leverages zero/few-shot learning via prompting
- **Unstructured Data Mastery:** Natively processes raw text and code
- **Dynamic Adaptability:** Integrates private, real-time data via RAG
- **Intuitive Interaction:** Steers complex logic and agentic reasoning using natural language

## Tech Stack

| Layer | Tools |
|---|---|
| Frontend | React, Next.js, Tailwind, CSS |
| Backend | FastAPI (ASGI), Pydantic (models & validation) |
| Database | Neon (Serverless Postgres) |
| AI Agents | LangGraph, MCP Server |
| Deployment | Docker |

## AI Agents

All agents below are fully implemented.

| Agent | Description |
|---|---|
| **Skill Extractor** | Reads CVs and documents to find and save employees' skills (Extraction → Reflection → Summarization). |
| **Project Analyzer** | Reads project briefs, finds required skills and team size, and decomposes them into a dependency-aware task graph (Decomposition → Inference → Structuring). |
| **Team Builder** | Matches employees to projects using semantic resource allocation (dense vector embeddings + cosine similarity coverage scoring). |
| **Chatbot** | Schema-aware assistant that turns manager questions into safe, read-only SQL and returns clear insights (Request → LLM → MCP Server → DB Execution → Response). |
| **Learning Coach** | Searches the web for courses and materials to fill missing skills. |
| **Timeline Reviewer** | Checks project tasks to find possible delays or problems early. |
| **Alerting Agent** | Notifies managers of risks, delays, or overloads. |
| **Report Generator** | Automatically builds end-of-project reports with results and key data. |
| **Task Finder** | Searches previous tasks to help resolve ongoing troubled tasks. |

## Features

- Dashboard
- Team Suggestions
- Alert Center
- Employee Skills Page
- Project Profile Page
- Learning Plans
- Reports
- Admin Panel

## Comparison with Existing Tools

| Feature | Jira | Trello | Asana | ClickUp | **Constella** |
|---|---|---|---|---|---|
| Primary Purpose | Issue tracking, Agile PM | Visual task management, Kanban | Task & workflow management | All-in-one productivity | Employee skill & project optimization |
| Timeline/Deadline Review | via sprints | N/A | via milestones | via timelines | Identifies risks of delays & overloads |
| Report Generation | Limited | N/A | Limited | Customizable | Full project summary reports |
| Alerts/Notifications | Intermediate | Basic | Intermediate | Intermediate | Advanced |
| Skill Detection | N/A | N/A | N/A | N/A | Extracts skills from CVs & documents |
| Project Requirement Analysis | N/A | N/A | N/A | N/A | Reads project descriptions & matches skills |
| Real-Time Assistance/Coaching | N/A | N/A | N/A | AI coach for Q&A | AI coach & historical search |
| Personality Integration (MBTI) | N/A | N/A | N/A | N/A | Employees take MBTI test to match roles |

## Team

**Under the supervision of:**
- Dr. Mahmoud Mounir
- TA. Mohamed Haroun

**Team Members:**
- Mohamed Ismail
- Mostafa Walid
- Mohamed Hany
- Basmala Elhabshy
- Bayan Istanbli
- Maryam Galal

## References

**Academic Articles**
1. M. Schröder. "AutoScrum: Automating Project Planning Using Large Language Models." arXiv. https://arxiv.org/abs/2306.03197 [accessed Nov. 17, 2025].
2. T. Fuller and V. Lender. "Overcoming Talent Stagnation: Enhancing Skills for Marketability." University of Phoenix Career Institute. [accessed Nov. 18, 2025].
3. J. H. Jessurun, M. C. D. P. Weggeman, G. G. Anthonio, and S. E. C. Gelper, "Theoretical Reflections on the Underutilization of Employee Talents in the Workplace and the Consequences," SAGE Open, vol. 10, no. 3, Article 2158244020938703, Jul. 2020, doi:10.1177/2158244020938703.

**Online Systems & Platforms**
4. Atlassian, "Jira Software," Atlassian Documentation, 2024. https://www.atlassian.com/software/jira
5. Trello, "Trello Boards, Lists, and Cards," Trello Product Overview, 2024. https://trello.com
6. Asana, "Asana Project Management Platform," Asana Product Guide, 2024. https://asana.com
7. ClickUp, "ClickUp Project Management Tool," ClickUp Product Overview, 2024. https://clickup.com

---
