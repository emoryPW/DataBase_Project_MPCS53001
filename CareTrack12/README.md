# CareTrack · 12 clinical questions

Unzip into the repository root alongside app_v2 and Team9_Health_Synthea. Start from that directory:

    app_v2/.venv/bin/python CareTrack12/start.py --database health_synthea

Open http://127.0.0.1:8602/. The clinical menu runs the twelve existing query builders from Mithil's clinic_gui.py (team revision a861b25). The left number is the presentation number, and the badge identifies the original SQL number Q7–Q18. The Add Reading tab writes through the existing CareTrack application. After saving, the goal-count shortcut opens question 6 (team SQL Q12).

This edition needs the existing app_v2 Python package, static files, database configuration and team 18-query SQL file on your Mac. It uses port 8602 independently of other versions. To test all twelve queries against MySQL, run in another terminal:

    app_v2/.venv/bin/python CareTrack12/check_live.py
