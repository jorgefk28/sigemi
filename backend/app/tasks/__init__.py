"""Celery task package (feature 08): OTP rotation and notification retries.

``app/worker.py`` owns the application and the Beat schedule; the tasks
live here so the schedule entries in ``worker.py`` keep pointing at
stable import paths.
"""
