"""StradIT Chief of Staff: the company version, kept apart from the personal app.

It has its own database, port, settings file (.env.stradit) and sign-in cookies. From personal_ai it uses only
db.py (database helpers) and web/security.py (password hashing): never its settings, its data or its AI service.
"""
