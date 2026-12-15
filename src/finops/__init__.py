"""finops: a small, production-shaped personal finance pipeline.

Flow:  Gmail (bank notification emails)
         -> finops.ingest   (extract + land raw, idempotent, watermark-driven)
         -> Postgres raw.*  (Supabase)
         -> dbt             (staging -> intermediate -> marts)
"""

__version__ = "0.1.0"
