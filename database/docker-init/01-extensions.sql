-- Runs once when the Docker volume is created. Migrations also create these (IF NOT EXISTS).
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
