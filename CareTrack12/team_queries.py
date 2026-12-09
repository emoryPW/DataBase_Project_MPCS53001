def query_1(values):
    query = ("SELECT r.ObservedAt, r.Value, r.TimeBasis "
             "FROM Reading AS r "
             "JOIN Device AS d ON d.DeviceID = r.DeviceID "
             "WHERE r.UserID = %s AND r.MetricCode = 'glucose' AND d.Type = 'isf' "
             "AND r.ObservedAt >= %s AND r.ObservedAt < DATE_ADD(%s, INTERVAL 1 DAY) "
             "ORDER BY r.ObservedAt "
             "LIMIT 20")
    return query, (values[0], values[1], values[2])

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
