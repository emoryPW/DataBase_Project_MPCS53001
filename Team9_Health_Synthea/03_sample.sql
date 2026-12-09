-- Insert records
START TRANSACTION;

INSERT INTO Clinician (ClinicianID, Name, Role)
VALUES
(1, 'Demo Primary', 'primary'),
(2, 'Demo Specialist', 'specialist'),
(3, 'Demo Coordinator', 'coordinator');

INSERT INTO `User` (UserID, SourceDataset, SourceSubject, Name, PrimaryClinicianID, PrimarySince)
VALUES
(1, 'fixture', 'u01', 'Demo A', 1, '2026-01-01'),
(2, 'fixture', 'u02', 'Demo B', 1, '2026-01-01');

INSERT INTO CareTeamMember (UserID, ClinicianID, ClinicianRole, Since)
VALUES
(1, 2, 'specialist', '2026-01-01'),
(1, 3, 'coordinator', '2026-01-01');

INSERT INTO Metric (MetricCode, Label, Unit)
VALUES
('pulse', 'Pulse', 'bpm'),
('sleep_duration', 'Sleep duration', 'minute');

INSERT INTO Device (DeviceID, UserID, Type, IssueDate)
VALUES
(1, 1, 'Demo wearable', '2026-01-01'),
(2, 2, 'Demo wearable', '2026-01-01');

INSERT INTO UserHistory (UserID, Category, Event, Status, OnsetDate)
VALUES
(1, 'demo', 'Monitoring started', 'active', '2026-01-01');

INSERT INTO Reading (ReadingID, DeviceID, UserID, MetricCode, ObservedAt, Value, TimeBasis)
VALUES
(1, 1, 1, 'pulse', '2026-01-02 09:00', 72, 'UTC'),
(2, 1, 1, 'pulse', '2026-01-02 09:01', 110, 'UTC'),
(3, 2, 2, 'pulse', '2026-01-02 09:01', 108, 'UTC'),
(4, 1, 1, 'sleep_duration', '2026-01-02 09:01', 410, 'UTC');

INSERT INTO Goal (GoalID, UserID, ClinicianID, AuthorRole, MetricCode, LowerBound, UpperBound, StartsAt, EndsAt)
VALUES
(1, 1, 1, 'primary', 'pulse', 50, 100, '2026-01-01', '2026-02-01'),
(2, 2, 1, 'primary', 'pulse', 50, 100, '2026-01-01', NULL);

INSERT INTO Alert (AlertID, ReadingID, GoalID, UserID, MetricCode, RaisedAt, Severity, Status)
VALUES
(1, 2, 1, 1, 'pulse', '2026-01-02 09:02', 'demo-high', 'open');

INSERT INTO Contact (ContactID, UserID, ClinicianID, AlertID, ContactedAt, Channel, Purpose, Status)
VALUES
(1, 1, 2, 1, '2026-01-02 09:10', 'phone', 'Demo check-in', 'completed');

INSERT INTO Review (UserID, ClinicianID, ContactID, ReviewedAt, Summary)
VALUES
(1, 1, 1, '2026-01-02 09:15', 'Demo review');

INSERT INTO Visit (VisitID, UserID, ClinicianID, StartsAt, EndsAt, Status)
VALUES
(1, 1, 2, '2026-01-03 09:00', '2026-01-03 10:00', 'completed');

INSERT INTO TreatmentPlan (TreatmentPlanID, UserID, AssignedByClinicianID, Name, TargetMetricCode, StartDate, Status)
VALUES
(1, 1, 2, 'Demo plan', 'pulse', '2026-01-02', 'active');

INSERT INTO Prescription (PrescriptionID, UserID, TreatmentPlanID, ClinicianID, AuthorRole, CoordinatorID, AlertID, DrugName, Dose, DoseUnit, Frequency, StartDate)
VALUES
(1, 1, 1, 2, 'specialist', 3, 1, 'Fictional item', 1, 'demo unit', 'demo schedule', '2026-01-02');

INSERT INTO `Procedure` (UserID, TreatmentPlanID, ClinicianID, VisitID, Name, PerformedAt)
VALUES
(1, 1, 2, 1, 'Demo assessment', '2026-01-03 09:10');

INSERT INTO InsurancePlan (PlanID, ProviderName, PlanName)
VALUES
(1, 'Sample insurer', 'Shared demo plan');

INSERT INTO Insurance (InsuranceID, UserID, PlanID, MemberNumber, StartDate, EndDate)
VALUES
(1, 1, 1, 'A-001', '2026-01-01', '2026-12-31'),
(2, 2, 1, 'B-002', '2026-01-01', NULL);

INSERT INTO Claim (PrescriptionID, InsuranceID, UserID, CoordinatorID, BilledAt, BilledAmount, Status)
VALUES
(1, 1, 1, 3, '2026-01-03 12:00', 45, 'submitted');

COMMIT;
