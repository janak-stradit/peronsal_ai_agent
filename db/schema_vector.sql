-- Optional: pgvector embeddings for semantic recall (idempotent).
-- Needs the pgvector extension (available on AWS RDS PostgreSQL).
-- vector(1024) = Amazon Titan Text Embeddings v2 / Cohere Embed v3 size.
CREATE EXTENSION IF NOT EXISTS vector;

ALTER TABLE brief.news_items ADD COLUMN IF NOT EXISTS embedding vector(1024);
ALTER TABLE people.contacts  ADD COLUMN IF NOT EXISTS embedding vector(1024);
ALTER TABLE meet.objections  ADD COLUMN IF NOT EXISTS embedding vector(1024);
ALTER TABLE book.interviews  ADD COLUMN IF NOT EXISTS embedding vector(1024);

CREATE INDEX IF NOT EXISTS ix_news_embedding       ON brief.news_items USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS ix_contacts_embedding   ON people.contacts  USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS ix_objections_embedding ON meet.objections  USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS ix_interviews_embedding ON book.interviews  USING hnsw (embedding vector_cosine_ops);
