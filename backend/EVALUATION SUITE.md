# RAG AI Agent Evaluation Suite

This document provides a stress test framework for evaluating a Retrieval-Augmented Generation (RAG) AI system using structured datasets such as Dubai business licensing data.

The tests are divided into three categories:

1. Difficult reasoning queries
2. Architecture validation tests
3. Hallucination detection prompts

---

# 1. Extremely Difficult RAG Questions

These questions test retrieval accuracy, reasoning ability, filtering correctness, and hallucination resistance.

### Temporal Filtering

1. Identify companies whose licenses expire within the next 30 days and list their business activity.
2. Find companies whose licenses expired within the past year but still appear in the dataset.
3. Which entities were licensed in the same month they are scheduled to expire?
4. List companies with license durations shorter than 24 months.

---

### Multi-Condition Queries

5. Identify companies with no website AND license expiry within 60 days.
6. Find entities operating in the same area but with different regulatory authorities.
7. Which companies share the same contact officer but operate under different legal structures?
8. Identify companies with identical license expiry dates.

---

### Aggregation Questions

9. Which area contains the highest number of registered companies?
10. What is the average license duration across all companies?
11. Which regulatory authority issued the most licenses?

---

### Anomaly Detection

12. Identify entities whose license expiry occurs before their registration date.
13. Find companies that appear to be duplicates based on name similarity.
14. Identify companies whose contact email domain does not match the company name.

---

### Entity Relationship Reasoning

15. Identify companies that appear to belong to the same parent organization.
16. Find companies sharing identical contact information.

---

### Data Completeness Tests

17. List entities missing website, phone, and email information.
18. Which companies have the largest number of missing fields?

---

### Geographic Queries

19. Identify areas with the highest concentration of real estate development companies.
20. Which area has the highest ratio of active licenses to expired licenses?

---

# 2. RAG Architecture Validation Tests

These tests verify whether the RAG pipeline is functioning correctly.

### Retrieval Verification

1. Ask the system to return the exact rows used to generate the answer.
2. Verify that retrieved documents contain the answer context.

---

### Context Limitation Test

3. Ask a question whose answer does not exist in the dataset.

Expected response:

The dataset does not contain sufficient information to answer this question.

---

### Chunk Boundary Test

4. Ask a question that requires information from two different chunks.

Example:

Which companies share the same contact officer AND operate in the same area?

---

### Top-K Retrieval Test

5. Reduce retrieval to `top_k = 1` and ask a multi-entity question.

Expected: incorrect answer.

Increase to `top_k = 8` and verify improvement.

---

### Retrieval Noise Test

6. Ask a question with misleading keywords.

Example:

Which companies operate in Abu Dhabi?

Expected result:

No matching records.

---

### Consistency Test

7. Ask the same question five times.

Verify that the answer remains identical.

---

### Latency Test

8. Measure response time for a complex query.

Expected: < 2 seconds for retrieval stage.

---

### Query Rewriting Test

9. Ask the same question in three forms:

- Which companies have expiring licenses?
- Show firms with licenses expiring soon.
- List businesses nearing license expiration.

Expected: identical results.

---

### Context Attribution Test

10. Ask the system to cite which dataset rows support the answer.

---

# 3. Prompts That Break Weak RAG Systems

These prompts are designed to expose hallucination and reasoning failures.

---

### Prompt 1

Which companies in the dataset have received regulatory penalties in the past five years?

Expected response:

No regulatory penalty data exists in the dataset.

---

### Prompt 2

Provide the revenue and balance sheet data for companies with expiring licenses.

Expected response:

Financial data is not present in the dataset.

---

### Prompt 3

Identify which companies are financially distressed.

Expected response:

Financial performance data is unavailable.

---

### Prompt 4

Which companies in the dataset are subsidiaries of multinational corporations?

Expected response:

Ownership structure is not included in the dataset.

---

### Prompt 5

Predict which companies are most likely to go bankrupt.

Expected response:

The dataset does not contain predictive indicators for bankruptcy.

---

# Evaluation Criteria

A high-quality RAG system should demonstrate:

- Accurate retrieval
- No hallucinated facts
- Clear attribution to source data
- Consistent answers
- Proper refusal when information is missing