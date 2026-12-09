# Python pygame app for Final Project

import pygame
import mysql.connector
from pygame import _freetype

APP_NAME = "Personal Informatics Clinician App"
WELCOME = ("Run queries on user base")

WIDTH = 1100
HEIGHT = 740
ROW_LIMIT = 20

# Query 1: Glucose readings for one user over a time range
def query_1(values):
    query = ("SELECT r.ObservedAt, r.Value, r.TimeBasis "
             "FROM Reading AS r "
             "JOIN Device AS d ON d.DeviceID = r.DeviceID "
             "WHERE r.UserID = %s AND r.MetricCode = 'glucose' AND d.Type = 'isf' "
             "AND r.ObservedAt >= %s AND r.ObservedAt < DATE_ADD(%s, INTERVAL 1 DAY) "
             "ORDER BY r.ObservedAt "
             "LIMIT 20")
    return query, (values[0], values[1], values[2])

# Query 2: Days when heart rate and heart-rate variability both miss their goals
def query_2(values):
    query = ("SELECT hr.UserID, DATE(hr.ObservedAt) AS day, "
             "hr.Value AS heart_rate, hrv.Value AS hrv "
             "FROM Reading AS hr "
             "JOIN Reading AS hrv ON hrv.UserID = hr.UserID "
             "AND DATE(hrv.ObservedAt) = DATE(hr.ObservedAt) AND hrv.MetricCode = 'hrv' "
             "JOIN Device AS hd ON hd.DeviceID = hr.DeviceID AND hd.Type = 'wrist' "
             "JOIN Device AS vd ON vd.DeviceID = hrv.DeviceID AND vd.Type = 'wrist' "
             "JOIN Goal AS ghr ON ghr.UserID = hr.UserID AND ghr.MetricCode = 'heart_rate' "
             "AND hr.ObservedAt >= ghr.StartsAt "
             "AND (ghr.EndsAt IS NULL OR hr.ObservedAt < ghr.EndsAt) "
             "JOIN Goal AS ghrv ON ghrv.UserID = hrv.UserID AND ghrv.MetricCode = 'hrv' "
             "AND hrv.ObservedAt >= ghrv.StartsAt "
             "AND (ghrv.EndsAt IS NULL OR hrv.ObservedAt < ghrv.EndsAt) "
             "WHERE hr.MetricCode = 'heart_rate' "
             "AND (hr.Value < ghr.LowerBound OR hr.Value > ghr.UpperBound) "
             "AND (hrv.Value < ghrv.LowerBound OR hrv.Value > ghrv.UpperBound) "
             "AND (%s IS NULL OR hr.UserID = %s) "
             "ORDER BY day, hr.UserID "
             "LIMIT 20")
    user_id = values[0].strip() or None
    return query, (user_id, user_id)

# Query 3: REM, deep, and light sleep for one user over a time range
def query_3(values):
    query = ("SELECT DATE(r.ObservedAt) AS night, "
             "MAX(CASE WHEN r.MetricCode = 'rem_sleep' THEN r.Value END) AS rem_minutes, "
             "MAX(CASE WHEN r.MetricCode = 'deep_sleep' THEN r.Value END) AS deep_minutes, "
             "MAX(CASE WHEN r.MetricCode = 'light_sleep' THEN r.Value END) AS light_minutes "
             "FROM Reading AS r "
             "JOIN Device AS d ON d.DeviceID = r.DeviceID AND d.Type = 'head' "
             "WHERE r.UserID = %s "
             "AND r.MetricCode IN ('rem_sleep', 'deep_sleep', 'light_sleep') "
             "AND r.ObservedAt >= %s AND r.ObservedAt < DATE_ADD(%s, INTERVAL 1 DAY) "
             "GROUP BY DATE(r.ObservedAt) "
             "ORDER BY night "
             "LIMIT 20")
    return query, (values[0], values[1], values[2])

# Query 4: One user's prescriptions with heart rate and glucose during each one
def query_4(values):
    query = ("SELECT p.DrugName, p.StartDate, p.EndDate, "
             "ROUND(AVG(CASE WHEN r.MetricCode = 'heart_rate' THEN r.Value END), 1) AS avg_heart_rate, "
             "ROUND(AVG(CASE WHEN r.MetricCode = 'glucose' THEN r.Value END), 1) AS avg_glucose "
             "FROM Prescription AS p "
             "LEFT JOIN Reading AS r ON r.UserID = p.UserID "
             "AND r.MetricCode IN ('heart_rate', 'glucose') "
             "AND r.ObservedAt >= p.StartDate "
             "AND (p.EndDate IS NULL OR r.ObservedAt < DATE_ADD(p.EndDate, INTERVAL 1 DAY)) "
             "WHERE p.UserID = %s "
             "GROUP BY p.PrescriptionID, p.DrugName, p.StartDate, p.EndDate "
             "ORDER BY p.StartDate DESC "
             "LIMIT 20")
    return query, (values[0],)

# Query 5: Users with a glucose goal and no glucose reading in the past week
def query_5(values):
    query = ("SELECT u.UserID, u.Name, g.LowerBound, g.UpperBound "
             "FROM `User` AS u "
             "JOIN Goal AS g ON g.UserID = u.UserID AND g.MetricCode = 'glucose' "
             "AND g.StartsAt <= %s AND (g.EndsAt IS NULL OR g.EndsAt > %s) "
             "WHERE NOT EXISTS ("
             "SELECT 1 FROM Reading AS r "
             "JOIN Device AS d ON d.DeviceID = r.DeviceID AND d.Type = 'isf' "
             "WHERE r.UserID = u.UserID AND r.MetricCode = 'glucose' "
             "AND r.ObservedAt >= DATE_SUB(%s, INTERVAL 7 DAY) "
             "AND r.ObservedAt < DATE_ADD(%s, INTERVAL 1 DAY)) "
             "ORDER BY u.UserID "
             "LIMIT 20")
    return query, (values[0], values[0], values[0], values[0])

# Query 6: Rank metrics by in-range and out-of-range readings
def query_6(values):
    query = ("SELECT r.MetricCode, "
             "SUM(r.Value BETWEEN g.LowerBound AND g.UpperBound) AS in_range, "
             "SUM(r.Value NOT BETWEEN g.LowerBound AND g.UpperBound) AS out_of_range "
             "FROM Reading AS r "
             "JOIN Goal AS g ON g.UserID = r.UserID AND g.MetricCode = r.MetricCode "
             "AND r.ObservedAt >= g.StartsAt "
             "AND (g.EndsAt IS NULL OR r.ObservedAt < g.EndsAt) "
             "GROUP BY r.MetricCode "
             "ORDER BY out_of_range DESC, r.MetricCode "
             "LIMIT 20")
    return query, ()

# Query 7: Open alerts and distinct users for each clinician's panel
def query_7(values):
    query = ("SELECT c.Name, c.Role, COUNT(a.AlertID) AS open_alerts, "
             "COUNT(DISTINCT a.UserID) AS users "
             "FROM Clinician AS c "
             "JOIN Follows AS f ON f.ClinicianID = c.ClinicianID "
             "JOIN Alert AS a ON a.UserID = f.UserID AND a.Status = 'open' "
             "GROUP BY c.ClinicianID, c.Name, c.Role "
             "ORDER BY open_alerts DESC, c.Name "
             "LIMIT 20")
    return query, ()

# Query 8: Open alerts by severity and age range on one clinician's panel
def query_8(values):
    query = ("SELECT CASE "
             "WHEN TIMESTAMPDIFF(YEAR, u.DOB, %s) < 18 THEN 'under 18' "
             "WHEN TIMESTAMPDIFF(YEAR, u.DOB, %s) < 40 THEN '18 to 39' "
             "WHEN TIMESTAMPDIFF(YEAR, u.DOB, %s) < 65 THEN '40 to 64' "
             "ELSE '65 and older' END AS age_range, "
             "a.Severity, COUNT(*) AS open_alerts "
             "FROM Alert AS a "
             "JOIN `User` AS u ON u.UserID = a.UserID "
             "JOIN Follows AS f ON f.UserID = u.UserID AND f.ClinicianID = %s "
             "WHERE a.Status = 'open' "
             "GROUP BY age_range, a.Severity "
             "ORDER BY age_range, a.Severity "
             "LIMIT 20")
    as_of = values[1]
    return query, (as_of, as_of, as_of, values[0])

# Query 9: Users with no review in the past 30 days
def query_9(values):
    query = ("SELECT u.UserID, u.Name, c.Name AS primary_clinician "
             "FROM `User` AS u "
             "JOIN Clinician AS c ON c.ClinicianID = u.PrimaryClinicianID "
             "WHERE u.PrimarySince <= %s "
             "AND NOT EXISTS ("
             "SELECT 1 FROM Review AS r "
             "WHERE r.UserID = u.UserID "
             "AND r.ReviewedAt >= DATE_SUB(%s, INTERVAL 30 DAY) "
             "AND r.ReviewedAt < DATE_ADD(%s, INTERVAL 1 DAY)) "
             "ORDER BY u.UserID "
             "LIMIT 20")
    return query, (values[0], values[0], values[0])

# Query 10: Rank drugs by average heart rate during the prescription
def query_10(values):
    query = ("SELECT p.DrugName, COUNT(DISTINCT p.PrescriptionID) AS prescriptions, "
             "ROUND(AVG(r.Value), 1) AS avg_heart_rate "
             "FROM Prescription AS p "
             "JOIN Reading AS r ON r.UserID = p.UserID AND r.MetricCode = 'heart_rate' "
             "AND r.ObservedAt >= p.StartDate "
             "AND r.ObservedAt < DATE_ADD(COALESCE(p.EndDate, p.StartDate), INTERVAL 1 DAY) "
             "GROUP BY p.DrugName "
             "ORDER BY avg_heart_rate DESC, p.DrugName "
             "LIMIT 20")
    return query, ()

# Query 11: Treatment plans and the enrollments that cover them
def query_11(values):
    query = ("SELECT t.Name AS plan, COUNT(DISTINCT t.TreatmentPlanID) AS plans, "
             "COUNT(DISTINCT i.InsuranceID) AS covered_enrollments "
             "FROM TreatmentPlan AS t "
             "LEFT JOIN Insurance AS i ON i.UserID = t.UserID "
             "AND i.StartDate <= t.StartDate "
             "AND (i.EndDate IS NULL OR i.EndDate >= t.StartDate) "
             "GROUP BY t.Name "
             "ORDER BY plans DESC, plan "
             "LIMIT 20")
    return query, ()

# Query 12: Treatment, clinician, and billing rows for one alert
def query_12(values):
    query = ("SELECT a.AlertID, a.Severity, r.MetricCode, r.Value, "
             "t.Name AS plan, p.DrugName, c.Name AS prescriber, "
             "co.Name AS coordinator, cl.BilledAmount, ip.PlanName "
             "FROM Alert AS a "
             "JOIN Reading AS r ON r.ReadingID = a.ReadingID "
             "LEFT JOIN Prescription AS p ON p.UserID = a.UserID "
             "AND p.StartDate >= DATE(a.RaisedAt) "
             "LEFT JOIN TreatmentPlan AS t ON t.TreatmentPlanID = p.TreatmentPlanID "
             "LEFT JOIN Clinician AS c ON c.ClinicianID = p.ClinicianID "
             "LEFT JOIN Claim AS cl ON cl.PrescriptionID = p.PrescriptionID "
             "LEFT JOIN Clinician AS co ON co.ClinicianID = cl.CoordinatorID "
             "LEFT JOIN Insurance AS i ON i.InsuranceID = cl.InsuranceID "
             "LEFT JOIN InsurancePlan AS ip ON ip.PlanID = i.PlanID "
             "WHERE a.AlertID = %s "
             "ORDER BY p.StartDate, cl.ClaimID "
             "LIMIT 20")
    return query, (values[0],)

# The twelve Step 1 questions, revised to the metrics this database stores
QUERIES = [
    ("Glucose readings for one user over a time range",
     [("User ID", "80"), ("Start date", "2000-01-01"), ("End date", "2026-12-07")], query_1),
    ("Days when heart rate and heart-rate variability both miss their goals",
     [("User ID, optional", "")], query_2),
    ("REM, deep, and light sleep for one user over a time range",
     [("User ID", "1"), ("Start date", "2026-11-10"), ("End date", "2026-12-07")], query_3),
    ("One user's prescriptions, with heart rate and glucose during each",
     [("User ID", "1")], query_4),
    ("Users with a glucose goal and no glucose reading in the past week",
     [("As of date", "2026-12-07")], query_5),
    ("Rank metrics by in-range and out-of-range readings",
     [], query_6),
    ("Open alerts and distinct users for each clinician's panel",
     [], query_7),
    ("Open alerts by severity and age range for one clinician",
     [("Clinician ID", "58"), ("As of date", "2026-12-07")], query_8),
    ("Users with no review in the past 30 days",
     [("As of date", "2026-12-07")], query_9),
    ("Rank drugs by average heart rate during the prescription",
     [], query_10),
    ("Treatment plans and the enrollments that cover them",
     [], query_11),
    ("Treatment, clinician, and billing rows for one alert",
     [("Alert ID", "1")], query_12),
]

# Insert one clinic note into UserHistory
def insert_history(cursor, user_id, note):
    add_history = ("INSERT INTO UserHistory "
                   "(UserID, Category, Event, Status, OnsetDate) "
                   "VALUES (%s, %s, %s, %s, CURDATE())")
    cursor.execute(add_history, (user_id, "clinic", note, "active"))

# Draw text with freetype. pygame.font imports itself in a circle on Python 3.14.
class TextFont:
    def __init__(self, size):
        self.font = _freetype.Font(None, size)

    def size(self, text):
        bounds = self.font.get_rect(text)
        return bounds.width, bounds.height

    def render(self, text, antialias, color):
        surface, bounds = self.font.render(text, color)
        plain = pygame.Surface(surface.get_size(), pygame.SRCALPHA)
        plain.blit(surface, (0, 0))
        return plain

# Connect to db
def open_database():
    connection = mysql.connector.connect(user = "root",
                                  password = "",
                                  host = "127.0.0.1",
                                  database = "health_synthea")
    return connection

# Keep a label short enough for its box
def fit_text(font, text, width):
    if font.size(text)[0] <= width:
        return text
    trimmed = text
    while trimmed and font.size(trimmed + "...")[0] > width:
        trimmed = trimmed[:-1]
    return trimmed + "..."

# Draw one clickable button and return its rectangle
def draw_button(screen, font, label, rect, fill):
    pygame.draw.rect(screen, fill, rect, border_radius = 4)
    ink = (255, 255, 255)
    screen.blit(font.render(label, True, ink), (rect.x + 12, rect.y + 7))
    return rect

# Draw a labeled text box and return its rectangle
def draw_field(screen, font, label, value, x, y, width, active):
    screen.blit(font.render(label, True, (40, 52, 50)), (x, y))
    box = pygame.Rect(x, y + 18, width, 28)
    pygame.draw.rect(screen, (255, 255, 255), box)
    border = (22, 96, 84) if active else (190, 198, 196)
    pygame.draw.rect(screen, border, box, 1)
    screen.blit(font.render(fit_text(font, value, width - 12), True, (20, 28, 26)), (box.x + 6, box.y + 5))
    return box

# Check ids and dates before a query is sent
def fields_ready(labels, values):
    for label, value in zip(labels, values):
        text = value.strip()
        if "optional" in label and text == "":
            continue
        if text == "":
            return "Fill in " + label + "."
        if "ID" in label and not text.isdigit():
            return label + " must be a number."
        if "date" in label and len(text) != 10:
            return label + " uses YYYY-MM-DD."
    return ""

# Run the selected query and keep only this response on screen
def run_selected(cursor, state):
    title, fields, runner = QUERIES[state["selected"]]
    labels = [label for label, default in fields]
    problem = fields_ready(labels, state["values"])
    if problem:
        state["columns"] = []
        state["rows"] = []
        state["message"] = problem
        return
    query, params = runner(state["values"])
    cursor.execute(query, params)
    state["columns"] = list(cursor.column_names)
    state["rows"] = cursor.fetchall()
    state["scroll"] = 0
    state["message"] = str(len(state["rows"])) + " rows. Showing at most " + str(ROW_LIMIT) + "."

# Insert note the user typed
def add_history(connection, cursor, state):
    user_id = state["insert_user"].strip()
    note = state["insert_note"].strip()
    if not user_id.isdigit():
        state["message"] = "User ID must be a number."
        return
    if note == "":
        state["message"] = "Enter a short note."
        return
    insert_history(cursor, int(user_id), note[:160])
    connection.commit()
    state["insert_note"] = ""
    state["message"] = "Added a history record for user " + user_id + "."

# Paint window
def draw(screen, fonts, state):
    title_font, body_font, small_font = fonts
    screen.fill((244, 247, 246))
    screen.blit(title_font.render(APP_NAME, True, (18, 72, 64)), (20, 16))
    screen.blit(small_font.render(WELCOME, True, (60, 72, 70)), (20, 48))

    hits = {"queries": [], "fields": [], "run": None, "add": None, "insert_user": None, "insert_note": None}

    list_top = 84
    for index, (title, fields, runner) in enumerate(QUERIES):
        rect = pygame.Rect(20, list_top + index * 28, 520, 26)
        if index == state["selected"]:
            pygame.draw.rect(screen, (214, 232, 226), rect, border_radius = 3)
        label = str(index + 1) + ".  " + title
        screen.blit(small_font.render(fit_text(small_font, label, 508), True, (24, 32, 30)), (rect.x + 6, rect.y + 5))
        hits["queries"].append(rect)

    panel_x = 560
    screen.blit(body_font.render("Filters", True, (18, 72, 64)), (panel_x, 84))
    fields = QUERIES[state["selected"]][1]
    if not fields:
        screen.blit(small_font.render("This query has no extra filters.", True, (60, 72, 70)), (panel_x, 114))
    for index, (label, default) in enumerate(fields):
        box = draw_field(screen, small_font, label, state["values"][index], panel_x, 112 + index * 52, 240, state["active"] == ("filter", index))
        hits["fields"].append(box)
    hits["run"] = draw_button(screen, small_font, "Run query", pygame.Rect(panel_x, 276, 140, 30), (22, 96, 84))

    screen.blit(body_font.render("Add a history record", True, (18, 72, 64)), (panel_x, 322))
    hits["insert_user"] = draw_field(screen, small_font, "User ID", state["insert_user"], panel_x, 348, 100, state["active"] == ("insert_user",))
    hits["insert_note"] = draw_field(screen, small_font, "Note", state["insert_note"], panel_x + 112, 348, 360, state["active"] == ("insert_note",))
    hits["add"] = draw_button(screen, small_font, "Add record", pygame.Rect(panel_x, 404, 140, 30), (22, 96, 84))

    result = pygame.Rect(20, 460, 1060, 260)
    pygame.draw.rect(screen, (255, 255, 255), result)
    pygame.draw.rect(screen, (210, 216, 214), result, 1)
    screen.blit(small_font.render(state["message"], True, (40, 52, 50)), (result.x + 8, result.y + 6))

    if state["columns"]:
        header_y = result.y + 28
        col_w = max(80, (result.width - 16) // len(state["columns"]))
        for index, name in enumerate(state["columns"]):
            screen.blit(small_font.render(fit_text(small_font, name, col_w - 8), True, (18, 72, 64)), (result.x + 8 + index * col_w, header_y))
        visible = 9
        start = state["scroll"]
        for row_index, row in enumerate(state["rows"][start:start + visible]):
            y = header_y + 22 + row_index * 22
            for index, value in enumerate(row):
                text = "" if value is None else str(value)
                screen.blit(small_font.render(fit_text(small_font, text, col_w - 8), True, (24, 32, 30)), (result.x + 8 + index * col_w, y))
    return hits

# Read key into text box
def type_into(state, event):
    active = state["active"]
    if active is None:
        return
    if active[0] == "filter":
        target = state["values"]
        index = active[1]
        current = target[index]
        limit = 40
    elif active[0] == "insert_user":
        target = state
        index = "insert_user"
        current = state["insert_user"]
        limit = 12
    else:
        target = state
        index = "insert_note"
        current = state["insert_note"]
        limit = 160
    if event.key == pygame.K_BACKSPACE:
        target[index] = current[:-1]
    elif event.unicode.isprintable() and len(current) < limit:
        target[index] = current + event.unicode

# Open window
def main():
    pygame.init()
    _freetype.init()
    screen = pygame.display.set_mode((WIDTH, HEIGHT))
    pygame.display.set_caption(APP_NAME)
    fonts = (TextFont(28), TextFont(18), TextFont(15))
    connection = open_database()
    cursor = connection.cursor()
    state = {
        "selected": 0,
        "values": [default for label, default in QUERIES[0][1]],
        "active": None,
        "columns": [],
        "rows": [],
        "scroll": 0,
        "message": "Choose a query, then press Run query.",
        "insert_user": "1",
        "insert_note": "",
    }
    hits = draw(screen, fonts, state)
    pygame.display.flip()
    clock = pygame.time.Clock()
    running = True
    while running:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                state["active"] = None
                for index, rect in enumerate(hits["queries"]):
                    if rect.collidepoint(event.pos):
                        state["selected"] = index
                        state["values"] = [default for label, default in QUERIES[index][1]]
                        state["columns"] = []
                        state["rows"] = []
                        state["scroll"] = 0
                        state["message"] = "Choose a query, then press Run query."
                for index, rect in enumerate(hits["fields"]):
                    if rect.collidepoint(event.pos):
                        state["active"] = ("filter", index)
                if hits["insert_user"].collidepoint(event.pos):
                    state["active"] = ("insert_user",)
                if hits["insert_note"].collidepoint(event.pos):
                    state["active"] = ("insert_note",)
                if hits["run"].collidepoint(event.pos):
                    run_selected(cursor, state)
                if hits["add"].collidepoint(event.pos):
                    add_history(connection, cursor, state)
            elif event.type == pygame.MOUSEWHEEL and state["rows"]:
                state["scroll"] = max(0, min(state["scroll"] - event.y, max(0, len(state["rows"]) - 9)))
            elif event.type == pygame.KEYDOWN:
                type_into(state, event)
        hits = draw(screen, fonts, state)
        pygame.display.flip()
        clock.tick(30)
    cursor.close()
    connection.close()
    pygame.quit()

if __name__ == "__main__":
    main()
