# AI Agent Workflow

Project: Web AI Analyst — Dubai Real Estate AI Assistant  
Document Type: Agent Workflow  
Version: 1.0  
Date: 2026-03-11  

---

# 1. Purpose

This document explains the **AI agent workflow** used in the Web AI Analyst platform.

The agent is responsible for:

- detecting user intent
- routing the request
- retrieving data
- reasoning over results
- verifying evidence
- generating structured responses

---

# 2. High Level Agent Flow

User Question  
↓  
Input Validation  
↓  
Intent Detection  f
↓  
Route Selection  
↓  
Tool Execution / Retrieval  
↓  
Reasoning  
↓  
Verification  
↓  
Coverage Assessment  
↓  
Safe Notice Builder  
↓  
Action Card Generator  
↓  
Response Formatter  

---

# 3. Intent Detection

The system classifies user questions into the following intents:

lookup  
comparison  
aggregation  
trend_analysis  
calculator  
discovery  
document_qa  
file_chat  
forecast  

Example:

Question:
