-- Q1: Synthea cohort and its encounter-date range
SELECT COUNT(DISTINCT u.UserID) AS patients, COUNT(*) AS visits,
  MIN(v.StartsAt) AS first_visit, MAX(v.StartsAt) AS last_visit
FROM Visit AS v
JOIN `User` AS u ON u.UserID = v.UserID
WHERE u.SyntheaRow IS NOT NULL AND v.SyntheaRow IS NOT NULL;

-- Q2: Most frequent Synthea medication descriptions
SELECT DrugName, COUNT(*) AS prescriptions, COUNT(DISTINCT UserID) AS patients
FROM Prescription
WHERE SyntheaRow IS NOT NULL
GROUP BY DrugName
ORDER BY prescriptions DESC, DrugName
LIMIT 10;

-- Q3: Visits with conditions, prescriptions and procedures, without multiplying detail rows
WITH h AS (SELECT VisitID, COUNT(*) AS n FROM UserHistory GROUP BY VisitID),
     m AS (SELECT VisitID, COUNT(*) AS n FROM Prescription GROUP BY VisitID),
     p AS (SELECT VisitID, COUNT(*) AS n FROM `Procedure` GROUP BY VisitID)
SELECT v.SourceUUID AS encounter, u.SourceSubject AS patient, v.StartsAt,
  COALESCE(h.n, 0) AS conditions, COALESCE(m.n, 0) AS prescriptions,
  COALESCE(p.n, 0) AS procedures
FROM Visit AS v
JOIN `User` AS u ON u.UserID = v.UserID
LEFT JOIN h ON h.VisitID = v.VisitID
LEFT JOIN m ON m.VisitID = v.VisitID
LEFT JOIN p ON p.VisitID = v.VisitID
WHERE v.SyntheaRow IS NOT NULL
ORDER BY procedures DESC, prescriptions DESC, v.SourceUUID
LIMIT 10;

-- Q4: Step 1 goal-range counts. Only readings covered by a goal at their timestamp.
SELECT r.MetricCode,
  SUM(r.Value BETWEEN g.LowerBound AND g.UpperBound) AS in_range,
  SUM(r.Value NOT BETWEEN g.LowerBound AND g.UpperBound) AS out_of_range
FROM Reading AS r
JOIN Goal AS g ON g.UserID = r.UserID AND g.MetricCode = r.MetricCode
  AND r.ObservedAt >= g.StartsAt AND (g.EndsAt IS NULL OR r.ObservedAt < g.EndsAt)
GROUP BY r.MetricCode
ORDER BY out_of_range DESC, r.MetricCode;

-- Q5: Step 1 care-panel follow-up. Demo cohort, as of 2026-01-10 UTC.
SELECT u.SourceSubject, c.Name AS primary_clinician
FROM `User` AS u
JOIN Clinician AS c ON c.ClinicianID = u.PrimaryClinicianID
WHERE u.SourceDataset = 'fixture' AND u.PrimarySince <= '2026-01-10'
  AND NOT EXISTS (
    SELECT 1 FROM Review AS r
    WHERE r.UserID = u.UserID
      AND r.ReviewedAt >= '2025-12-11' AND r.ReviewedAt < '2026-01-10'
  )
ORDER BY u.SourceSubject;

-- Q6: Step 1 treatment, clinician and billing history for demo alert 1
SELECT a.AlertID, t.Name AS plan, p.DrugName, c.Name AS prescriber,
  co.Name AS coordinator, cl.BilledAmount, cl.Status AS claim_status,
  ip.ProviderName, ip.PlanName
FROM Alert AS a
LEFT JOIN Prescription AS p ON p.AlertID = a.AlertID
LEFT JOIN TreatmentPlan AS t ON t.TreatmentPlanID = p.TreatmentPlanID
LEFT JOIN Clinician AS c ON c.ClinicianID = p.ClinicianID
LEFT JOIN Claim AS cl ON cl.PrescriptionID = p.PrescriptionID
LEFT JOIN Clinician AS co ON co.ClinicianID = cl.CoordinatorID
LEFT JOIN Insurance AS i ON i.InsuranceID = cl.InsuranceID
LEFT JOIN InsurancePlan AS ip ON ip.PlanID = i.PlanID
WHERE a.AlertID = 1
ORDER BY p.PrescriptionID, cl.ClaimID;
