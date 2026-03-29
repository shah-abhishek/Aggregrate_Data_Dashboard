# DATA_PIPELINE_ARCHITECTURE.md

# Web AI Analyst — Data Pipeline Architecture

Project: Web AI Analyst — Dubai Real Estate AI Assistant  
Document Type: Data Pipeline Architecture  
Version: 1.0  
Date: 2026-03-11  

---

# 1. Purpose

This document explains the **data pipeline architecture** used by the Web AI Analyst platform.

The pipeline is responsible for transforming raw data sources into:

- searchable RAG knowledge
- analytics datasets
- forecast-ready datasets
- AI responses

The pipeline ensures data flows reliably from **external sources to the AI system**.

---

# 2. High Level Data Flow

External Data Sources  
↓  
Object Storage (MinIO)  
↓  
Ingestion Trigger / Webhook  
↓  
Worker Queue (ARQ)  
↓  
Data Processing  
↓  
Chunk Generation  
↓  
Embedding Generation  
↓  
Vector Database (pgvector)  
↓  
RAG Retrieval  
↓  
LLM Answer Generation  

---

# 3. Data Sources

Primary sources include:

Dubai Pulse datasets  
Dubai Land Department datasets  
government open data portals  
internal curated datasets  
uploaded user CSV files  

Examples:

Commercial property transactions  
Residential property transactions  
Area price indexes  
Property rent values  

---

# 4. Object Storage Layer

Technology:

MinIO

Purpose:

Store raw data files before processing.

Example structure:

minio-bucket/
    dubai-pulse/
        commercial_transactions.csv
        residential_transactions.csv
    user-uploads/
        user_file_1.csv
        user_file_2.csv

Benefits:

- scalable storage
- reliable ingestion
- decoupled processing

---

# 5. Ingestion Trigger

When a new file is uploaded to storage:

Upload Event  
↓  
Webhook Trigger  
↓  
Worker Job Created  

The webhook notifies the backend system that new data is available.

Example event:

file_uploaded  
bucket = dubai-pulse  
object = commercial_transactions.csv  

---

# 6. Worker Queue

Technology:

ARQ (async Redis queue)

Responsibilities:

- run background jobs
- process ingestion tasks
- avoid blocking API requests

Worker jobs include:

parse dataset  
generate chunks  
generate embeddings  
store vector records  

---

# 7. Data Processing Stage

The worker reads the raw dataset and prepares it for ingestion.

Steps:

load CSV file  
validate schema  
normalize columns  
clean text values  
generate metadata  

Example metadata:

source_url  
source_org  
dataset_name  
ingestion_date  

---

# 8. Chunk Generation

Large documents or datasets are split into smaller chunks.

Example:

Original dataset row:

Commercial Transaction  
Area: Business Bay  
Sale Price: 1,440,582 AED  
Meter Sale Price: 7,385 AED  

Converted chunk:

Business Bay commercial office transaction price was 1,440,582 AED with a meter sale price of 7,385 AED.

Chunk metadata includes:

chunk_id  
dataset_name  
row_hash  
area_name  
property_type  

---

# 9. Embedding Generation

Each chunk is converted into a vector representation.

Example pipeline:

Chunk Text  
↓  
Embedding Model  
↓  
Vector Representation  

Example models:

bge-m3  
bge-small-en-v1.5  
sentence-transformers models  

The vector represents the semantic meaning of the chunk.

---

# 10. Vector Storage

Technology:

PostgreSQL + pgvector

Each chunk is stored with its embedding.

Example record:

chunk_id  
embedding_vector  
chunk_text  
source_url  
source_org  
last_updated_at  

Benefits:

- fast semantic search
- scalable vector storage
- relational metadata support

---

# 11. Retrieval Layer

When a user asks a question:

User Query  
↓  
Query Embedding  
↓  
Vector Search  
↓  
Keyword Search  
↓  
Reciprocal Rank Fusion  
↓  
Top Context Chunks  

These chunks are passed to the LLM.

---

# 12. Analytics Pipeline

Some questions require structured data analysis instead of document retrieval.

Example question:

Show commercial property transaction trend in Dubai.

Pipeline:

User Query  
↓  
Intent Detection  
↓  
SQL Analytics Engine  
↓  
Database Query  
↓  
Aggregation Result  
↓  
Chart Generation  
↓  
LLM Explanation  

---

# 13. Forecast Pipeline

For predictive analytics:

Example question:

Predict property price trend in Business Bay next year.

Pipeline:

Historical Dataset  
↓  
Feature Engineering  
↓  
Time Series Dataset  
↓  
Forecast Model  
↓  
Prediction Output  
↓  
LLM Explanation  

Possible models:

LSTM  
Prophet  
Regression models  

---

# 14. File Chat Pipeline

Users can upload datasets and ask questions about them.

Pipeline:

User Upload CSV  
↓  
File Storage  
↓  
Chunk Generation  
↓  
Embedding Generation  
↓  
Vector Storage  
↓  
Scoped Retrieval  

Queries are restricted to the uploaded file.

Example:

Summarize risks in this dataset

---

# 15. Data Refresh Pipeline

Datasets must remain up to date.

Refresh process:

Scheduled Job  
↓  
Check Source Data  
↓  
Download Updated Dataset  
↓  
Reprocess Chunks  
↓  
Regenerate Embeddings  
↓  
Update Vector Store  

Recommended frequency:

Daily  
Weekly  

---

# 16. Data Quality Controls

The pipeline should include validation steps.

Examples:

schema validation  
duplicate row detection  
missing value detection  
column type validation  

Invalid datasets should be rejected or logged.

---

# 17. Observability

Pipeline metrics should track:

ingestion latency  
worker job failures  
embedding generation time  
vector indexing latency  
dataset freshness  

These metrics help detect pipeline issues early.

---

# 18. Failure Handling

Possible failures include:

file parsing errors  
embedding model failures  
worker crashes  
database connection errors  

Recommended handling:

retry worker job  
log failure details  
mark ingestion status  

---

# 19. Security Considerations

Sensitive information should never enter the RAG pipeline.

Examples:

passport numbers  
bank account numbers  
personal addresses  

PII detection should run during ingestion.

---

# 20. Summary

The data pipeline converts raw data into AI-ready knowledge.

External Data  
↓  
Storage  
↓  
Processing  
↓  
Chunking  
↓  
Embedding  
↓  
Vector Database  
↓  
Retrieval / Analytics / Forecast  
↓  
LLM Explanation  

This architecture enables the Web AI Analyst platform to deliver reliable, data-driven AI insights.