# Query 1: Open alerts and distinct users for each clinician's panel
def query_1(values):
    query = ("SELECT c.Name, c.Role, COUNT(a.AlertID) AS open_alerts, "
             "COUNT(DISTINCT a.UserID) AS users "
             "FROM Clinician AS c "
             "JOIN Follows AS f ON f.ClinicianID = c.ClinicianID "
             "JOIN Alert AS a ON a.UserID = f.UserID AND a.Status = 'open' "
             "GROUP BY c.ClinicianID, c.Name, c.Role "
             "ORDER BY open_alerts DESC, c.Name "
             "LIMIT 20")
    return query, ()

# Query 2: Readings inside and outside each goal
def query_2(values):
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

# Query 3: Medications prescribed most often
def query_3(values):
    query = ("SELECT DrugName, COUNT(*) AS prescriptions, COUNT(DISTINCT UserID) AS patients "
             "FROM Prescription "
             "WHERE SyntheaRow IS NOT NULL "
             "GROUP BY DrugName "
             "ORDER BY prescriptions DESC, DrugName "
             "LIMIT 10")
    return query, ()

# Query 4: Treatment plans and the enrollments that cover them
def query_4(values):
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

# Query 5: Visits with the most conditions, prescriptions, and procedures
def query_5(values):
    query = ("SELECT v.SourceUUID AS encounter, u.SourceSubject AS patient, v.StartsAt, "
             "(SELECT COUNT(*) FROM UserHistory AS h WHERE h.VisitID = v.VisitID) AS conditions, "
             "(SELECT COUNT(*) FROM Prescription AS m WHERE m.VisitID = v.VisitID) AS prescriptions, "
             "(SELECT COUNT(*) FROM `Procedure` AS p WHERE p.VisitID = v.VisitID) AS procedures "
             "FROM Visit AS v "
             "JOIN `User` AS u ON u.UserID = v.UserID "
             "WHERE v.SyntheaRow IS NOT NULL "
             "ORDER BY procedures DESC, prescriptions DESC, v.SourceUUID "
             "LIMIT 10")
    return query, ()

# Query 6: Users with no review in the past 30 days
def query_6(values):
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

# Query 7: Users with a glucose goal and no glucose reading in the past week
def query_7(values):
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

# Query 8: Open alerts by severity and age range for one clinician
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

# Query 9: Glucose readings for one user over a time range
def query_9(values):
    query = ("SELECT r.ObservedAt, r.Value, r.TimeBasis "
             "FROM Reading AS r "
             "JOIN Device AS d ON d.DeviceID = r.DeviceID "
             "WHERE r.UserID = %s AND r.MetricCode = 'glucose' AND d.Type = 'isf' "
             "AND r.ObservedAt >= %s AND r.ObservedAt < DATE_ADD(%s, INTERVAL 1 DAY) "
             "ORDER BY r.ObservedAt "
             "LIMIT 20")
    return query, (values[0], values[1], values[2])

# Query 10: REM, deep, and light sleep for one user over a time range
def query_10(values):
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

# Query 11: One user's prescriptions, with heart rate and glucose during each
def query_11(values):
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

# Query 12: Treatment, clinicians, and billing for one alert
def query_12(values):
    query = ("SELECT a.AlertID, t.Name AS plan, p.DrugName, c.Name AS prescriber, "
             "co.Name AS coordinator, cl.BilledAmount, cl.Status AS claim_status, "
             "i.ProviderName, i.PlanName "
             "FROM Alert AS a "
             "LEFT JOIN Prescription AS p ON p.AlertID = a.AlertID "
             "LEFT JOIN TreatmentPlan AS t ON t.TreatmentPlanID = p.TreatmentPlanID "
             "LEFT JOIN Clinician AS c ON c.ClinicianID = p.ClinicianID "
             "LEFT JOIN Claim AS cl ON cl.PrescriptionID = p.PrescriptionID "
             "LEFT JOIN Clinician AS co ON co.ClinicianID = cl.CoordinatorID "
             "LEFT JOIN Insurance AS i ON i.InsuranceID = cl.InsuranceID "
             "WHERE a.AlertID = %s "
             "ORDER BY p.PrescriptionID, cl.ClaimID "
             "LIMIT 20")
    return query, (values[0],)

# The twelve care-coordinator queries, broad panel questions first
QUERIES = [
    ("Open alerts and patients on each clinician's panel",
     [], query_1),
    ("Readings inside and outside each goal",
     [], query_2),
    ("Medications prescribed most often",
     [], query_3),
    ("Treatment plans and the enrollments that cover them",
     [], query_4),
    ("Visits with the most conditions, prescriptions, and procedures",
     [], query_5),
    ("Users with no review in the past 30 days",
     [("As of date", "2026-12-07")], query_6),
    ("Users with a glucose goal and no recent glucose reading",
     [("As of date", "2026-12-07")], query_7),
    ("Open alerts by age and severity for one clinician",
     [("Clinician ID", "58"), ("As of date", "2026-12-07")], query_8),
    ("Glucose readings for one user over a time range",
     [("User ID", "80"), ("Start date", "2000-01-01"), ("End date", "2026-12-07")], query_9),
    ("REM, deep, and light sleep for one user over a time range",
     [("User ID", "1"), ("Start date", "2026-11-10"), ("End date", "2026-12-07")], query_10),
    ("One user's prescriptions, with heart rate and glucose during each",
     [("User ID", "1")], query_11),
    ("Treatment, clinicians, and billing for one alert",
     [("Alert ID", "1")], query_12),
]
