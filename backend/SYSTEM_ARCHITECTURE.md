# SYSTEM_ARCHITECTURE.md

# Web AI Analyst — System Architecture

Project: Web AI Analyst — Dubai Real Estate AI Assistant  
Document Type: System Architecture  
Version: 1.0  
Date: 2026-03-11  

---

# 1. Overview

This document describes the complete architecture of the Web AI Analyst platform.

The system is designed to provide:

- conversational analytics
- real estate insights
- document-based question answering
- dataset analysis
- forecasting capabilities
- personalized AI assistance

The architecture combines:

- Retrieval-Augmented Generation (RAG)
- AI Agents
- analytics pipelines
- forecasting models
- hybrid search

---

# 2. High Level Architecture

User  
↓  
Frontend (React)  
↓  
Backend API (FastAPI)  
↓  
AI Agent Layer  
↓  
Query Orchestrator  
↓  
Retrieval + Analytics + Forecast Engines  
↓  
Database + Vector Store  

---

# 3. Frontend Layer

Technology:

React / Next.js

Responsibilities:

- chat interface
- visualization dashboards
- chart rendering
- citation display
- safe notice UI
- action cards
- dataset upload
- file chat interface
- user preference management

---

# 4. API Layer

Technology:

FastAPI

Responsibilities:

- authentication
- session management
- request validation
- routing requests to services
- returning structured responses

Main endpoints:

/api/query  
/api/files  
/api/profile  
/api/memory  
/api/feedback  

---

# 5. AI Agent Layer

The AI agent coordinates the reasoning process.

Responsibilities:

- intent detection
- query routing
- tool selection
- reasoning
- response verification

Example flow:

User Query  
↓  
Intent Detection  
↓  
Route Selection  
↓  
Execute Tool / Retrieval  
↓  
Reason Over Results  
↓  
Verify Evidence  
↓  
Generate Response  

---

# 6. Query Orchestrator

This component decides how to handle each request.

Possible routes:

RAG Retrieval  
SQL Analytics  
Trend Analysis  
Calculator  
Forecast Model  
File Chat  

---

# 7. RAG Retrieval Engine

Used for knowledge-based questions.

Pipeline:

User Query  
↓  
Query Rewriting  
↓  
Hybrid Search  
↓  
Reranking  
↓  
Context Builder  
↓  
LLM Answer Generation  
↓  
Citation Attachment  

---

# 8. Hybrid Search System

Search combines multiple methods.

Vector Search:

- embedding similarity
- pgvector

Keyword Search:

- full text search

Metadata Filters:

- location
- property type
- date range

Final ranking:

- reciprocal rank fusion
- reranker model

---

# 9. Vector Database

Current solution:

PostgreSQL + pgvector

Stores:

- document embeddings
- metadata
- chunk identifiers

Possible future upgrades:

- Qdrant
- Weaviate
- Milvus

---

# 10. Analytics Engine

Handles aggregation queries.

Example questions:

Total commercial transactions in 2023  
Average property price by area  
Revenue trends by property type  

Pipeline:

User Question  
↓  
Intent Detection  
↓  
SQL Query Builder  
↓  
Database Execution  
↓  
Chart Generation  
↓  
LLM Explanation  

---

# 11. Forecast Engine

Handles prediction requests.

Example:

Predict property price trend for Business Bay.

Pipeline:

Historical Dataset  
↓  
Feature Engineering  
↓  
Forecast Model  
↓  
Prediction Output  
↓  
LLM Explanation  

Possible models:

LSTM  
Prophet  
Time-series regression  

---

# 12. File Chat System

Allows analysis of uploaded datasets.

Process:

Upload CSV  
↓  
File Ingestion  
↓  
Row Chunking  
↓  
Embedding Generation  
↓  
Vector Storage  
↓  
Scoped Retrieval  

Queries are restricted to the uploaded file.

---

# 13. Personalization System

Stores user preferences.

Examples:

preferred language  
preferred property type  
preferred areas  
budget range  

Used to:

- boost retrieval results
- customize answers
- generate recommendations

---

# 14. Memory System

Stores user memory with consent.

Examples:

saved searches  
conversation preferences  
learning signals  

Memory expiration policy:

6–12 months

Automatic purge worker cleans expired memory.

---

# 15. Safety & Guardrails

System includes several safety mechanisms.

Citation requirement

Every claim should reference a source.

Safe notice

Displayed when evidence is insufficient.

Example:

"I could not fully verify this information from official sources."

PII protection

Sensitive user data is not stored or used for training.

---

# 16. Observability

System metrics to track:

retrieval latency  
LLM latency  
query success rate  
safe notice frequency  
user feedback score  
citation coverage  

---

# 17. Performance Targets

Retrieval latency < 300 ms  
First token response < 2 seconds  
Full response < 8 seconds  

Optimization methods:

caching  
embedding batching  
asynchronous workers  
streaming responses  

---

# 18. Security

Security features include:

user authentication  
file isolation  
allowlisted knowledge sources  
data encryption  
account deletion workflow  

---

# 19. Future Improvements

Planned improvements:

multi-agent architecture  
cross encoder reranker  
behavioral personalization  
market forecasting models  
investment recommendation engine  
knowledge graph integration  

---

# 20. Summary

The Web AI Analyst architecture combines:

RAG retrieval  
AI agents  
analytics engines  
forecast models  
personalization systems  

This design enables the platform to function as a complete **AI real estate intelligence system** capable of providing reliable insights, analytics, and predictions.