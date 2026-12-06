# SPARK literature search

SPARK is a paper search and question-answering system for the NIH SPARK challenge. Someone searches the biomedical literature in PubMed and PMC. The system answers from the passages it retrieved.

## Architecture

The corpus sits in Postgres. Retrieval is hybrid, and the two lists are merged before the model writes.

- Vector search uses pgvector.
- Keyword search uses Postgres full-text search.
- Reciprocal rank fusion combines the two ranked lists.
- Passage embeddings come from Amazon Titan.
- An LLM writes the answer on top of the retrieved passages.
- AWS CDK defines the demo tier. It runs on Fargate at about $90 a month.

## Stack

Postgres, pgvector, Amazon Titan embeddings, an LLM answer layer, AWS CDK, and AWS Fargate.
