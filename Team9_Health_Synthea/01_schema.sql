-- Create tables
CREATE TABLE Clinician (
  SourceUUID CHAR(36) UNIQUE,
  SyntheaRow INT UNSIGNED UNIQUE,
  ClinicianID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  Name VARCHAR(120) NOT NULL,
  Role VARCHAR(16) NOT NULL,
  Specialty VARCHAR(100),
  PRIMARY KEY (ClinicianID),
  UNIQUE (ClinicianID, Role),
  CONSTRAINT checkClinicianRole CHECK (Role IN ('primary', 'specialist', 'coordinator'))
);

CREATE TABLE `User` (
  SyntheaRow INT UNSIGNED UNIQUE,
  UserID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  SourceDataset VARCHAR(64) NOT NULL,
  SourceSubject VARCHAR(128) NOT NULL,
  Name VARCHAR(120) NOT NULL,
  Sex VARCHAR(24),
  DOB DATE,
  Height DECIMAL(6,2),
  Weight DECIMAL(7,2),
  BloodType VARCHAR(8),
  Email VARCHAR(254),
  Phone VARCHAR(32),
  PrimaryClinicianID BIGINT UNSIGNED NOT NULL,
  PrimarySince DATE NOT NULL,
  PrimaryRole VARCHAR(16) NOT NULL DEFAULT 'primary',
  PRIMARY KEY (UserID),
  UNIQUE (SourceDataset, SourceSubject),
  FOREIGN KEY (PrimaryClinicianID, PrimaryRole) REFERENCES Clinician (ClinicianID, Role),
  CONSTRAINT checkUserHeight CHECK (Height > 0),
  CONSTRAINT checkUserWeight CHECK (Weight > 0),
  CONSTRAINT checkUserPrimaryRole CHECK (PrimaryRole = 'primary')
);

CREATE TABLE CareTeamMember (
  UserID BIGINT UNSIGNED NOT NULL,
  ClinicianID BIGINT UNSIGNED NOT NULL,
  ClinicianRole VARCHAR(16) NOT NULL,
  Since DATE NOT NULL,
  PRIMARY KEY (UserID, ClinicianID),
  FOREIGN KEY (UserID) REFERENCES `User` (UserID),
  FOREIGN KEY (ClinicianID, ClinicianRole) REFERENCES Clinician (ClinicianID, Role),
  CONSTRAINT checkCareTeamRole CHECK (ClinicianRole IN ('specialist', 'coordinator'))
);

CREATE VIEW Follows AS
SELECT UserID, PrimaryClinicianID AS ClinicianID, PrimarySince AS Since
FROM `User`
UNION ALL
SELECT UserID, ClinicianID, Since
FROM CareTeamMember;

CREATE TABLE Metric (
  MetricCode VARCHAR(40) NOT NULL,
  Label VARCHAR(100) NOT NULL,
  Unit VARCHAR(32) NOT NULL,
  PRIMARY KEY (MetricCode)
);

CREATE TABLE Device (
  DeviceID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  UserID BIGINT UNSIGNED NOT NULL,
  Type VARCHAR(80) NOT NULL,
  IssueDate DATE NOT NULL,
  EndDate DATE,
  PRIMARY KEY (DeviceID),
  UNIQUE (DeviceID, UserID),
  FOREIGN KEY (UserID) REFERENCES `User` (UserID),
  CONSTRAINT checkDeviceDates CHECK (EndDate IS NULL OR EndDate >= IssueDate)
);

CREATE TABLE Reading (
  ReadingID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  DeviceID BIGINT UNSIGNED NOT NULL,
  UserID BIGINT UNSIGNED NOT NULL,
  MetricCode VARCHAR(40) NOT NULL,
  ObservedAt DATETIME(6) NOT NULL,
  Value DECIMAL(14,4) NOT NULL,
  TimeBasis VARCHAR(40) NOT NULL,
  PRIMARY KEY (ReadingID),
  UNIQUE (DeviceID, MetricCode, ObservedAt),
  UNIQUE (ReadingID, UserID, MetricCode),
  FOREIGN KEY (DeviceID, UserID) REFERENCES Device (DeviceID, UserID),
  FOREIGN KEY (MetricCode) REFERENCES Metric (MetricCode)
);

CREATE TABLE Goal (
  GoalID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  UserID BIGINT UNSIGNED NOT NULL,
  ClinicianID BIGINT UNSIGNED NOT NULL,
  AuthorRole VARCHAR(16) NOT NULL,
  MetricCode VARCHAR(40) NOT NULL,
  LowerBound DECIMAL(14,4) NOT NULL,
  UpperBound DECIMAL(14,4) NOT NULL,
  StartsAt DATETIME(6) NOT NULL,
  EndsAt DATETIME(6),
  PRIMARY KEY (GoalID),
  UNIQUE (GoalID, UserID, MetricCode),
  INDEX (UserID, MetricCode, StartsAt),
  FOREIGN KEY (MetricCode) REFERENCES Metric (MetricCode),
  FOREIGN KEY (UserID) REFERENCES `User` (UserID),
  FOREIGN KEY (ClinicianID, AuthorRole) REFERENCES Clinician (ClinicianID, Role),
  CONSTRAINT checkGoalAuthor CHECK (AuthorRole IN ('primary', 'specialist')),
  CONSTRAINT checkGoalBounds CHECK (LowerBound <= UpperBound),
  CONSTRAINT checkGoalDates CHECK (EndsAt IS NULL OR EndsAt > StartsAt)
);

CREATE TABLE Alert (
  AlertID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  ReadingID BIGINT UNSIGNED NOT NULL,
  GoalID BIGINT UNSIGNED NOT NULL,
  UserID BIGINT UNSIGNED NOT NULL,
  MetricCode VARCHAR(40) NOT NULL,
  RaisedAt DATETIME(6) NOT NULL,
  Severity VARCHAR(24) NOT NULL,
  Status VARCHAR(24) NOT NULL,
  PRIMARY KEY (AlertID),
  UNIQUE (ReadingID),
  UNIQUE (AlertID, UserID),
  FOREIGN KEY (ReadingID, UserID, MetricCode) REFERENCES Reading (ReadingID, UserID, MetricCode),
  FOREIGN KEY (GoalID, UserID, MetricCode) REFERENCES Goal (GoalID, UserID, MetricCode)
);

CREATE TABLE Contact (
  ContactID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  UserID BIGINT UNSIGNED NOT NULL,
  ClinicianID BIGINT UNSIGNED NOT NULL,
  AlertID BIGINT UNSIGNED,
  ContactedAt DATETIME(6) NOT NULL,
  Channel VARCHAR(40) NOT NULL,
  Purpose VARCHAR(100) NOT NULL,
  Status VARCHAR(32) NOT NULL,
  Note TEXT,
  PRIMARY KEY (ContactID),
  UNIQUE (ContactID, UserID),
  FOREIGN KEY (UserID) REFERENCES `User` (UserID),
  FOREIGN KEY (ClinicianID) REFERENCES Clinician (ClinicianID),
  FOREIGN KEY (AlertID, UserID) REFERENCES Alert (AlertID, UserID)
);

CREATE TABLE Review (
  ReviewID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  UserID BIGINT UNSIGNED NOT NULL,
  ClinicianID BIGINT UNSIGNED NOT NULL,
  AuthorRole VARCHAR(16) NOT NULL DEFAULT 'primary',
  ContactID BIGINT UNSIGNED UNIQUE,
  ReviewedAt DATETIME(6) NOT NULL,
  Summary TEXT NOT NULL,
  PRIMARY KEY (ReviewID),
  FOREIGN KEY (UserID) REFERENCES `User` (UserID),
  FOREIGN KEY (ClinicianID, AuthorRole) REFERENCES Clinician (ClinicianID, Role),
  FOREIGN KEY (ContactID, UserID) REFERENCES Contact (ContactID, UserID),
  CONSTRAINT checkReviewAuthor CHECK (AuthorRole = 'primary')
);

CREATE TABLE Visit (
  SourceUUID CHAR(36) UNIQUE,
  SyntheaRow INT UNSIGNED UNIQUE,
  VisitID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  UserID BIGINT UNSIGNED NOT NULL,
  ClinicianID BIGINT UNSIGNED NOT NULL,
  StartsAt DATETIME(6) NOT NULL,
  EndsAt DATETIME(6) NOT NULL,
  Status VARCHAR(32) NOT NULL,
  PRIMARY KEY (VisitID),
  UNIQUE (VisitID, UserID),
  FOREIGN KEY (UserID) REFERENCES `User` (UserID),
  FOREIGN KEY (ClinicianID) REFERENCES Clinician (ClinicianID),
  CONSTRAINT checkVisitDates CHECK (EndsAt > StartsAt)
);

CREATE TABLE UserHistory (
  SyntheaRow INT UNSIGNED UNIQUE,
  HistoryID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  UserID BIGINT UNSIGNED NOT NULL,
  VisitID BIGINT UNSIGNED,
  Category VARCHAR(40) NOT NULL,
  Event VARCHAR(160) NOT NULL,
  Detail TEXT,
  Status VARCHAR(32) NOT NULL,
  OnsetDate DATE,
  EndDate DATE,
  PRIMARY KEY (HistoryID),
  FOREIGN KEY (VisitID, UserID) REFERENCES Visit (VisitID, UserID),
  FOREIGN KEY (UserID) REFERENCES `User` (UserID),
  CONSTRAINT checkHistoryDates CHECK (OnsetDate IS NULL OR EndDate IS NULL OR EndDate >= OnsetDate)
);

CREATE TABLE TreatmentPlan (
  SourceUUID CHAR(36) UNIQUE,
  SyntheaRow INT UNSIGNED UNIQUE,
  TreatmentPlanID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  UserID BIGINT UNSIGNED NOT NULL,
  VisitID BIGINT UNSIGNED,
  AssignedByClinicianID BIGINT UNSIGNED NOT NULL,
  Name VARCHAR(120) NOT NULL,
  TargetMetricCode VARCHAR(40),
  Description TEXT,
  StartDate DATE NOT NULL,
  EndDate DATE,
  Status VARCHAR(32) NOT NULL,
  PRIMARY KEY (TreatmentPlanID),
  UNIQUE (TreatmentPlanID, UserID),
  FOREIGN KEY (VisitID, UserID) REFERENCES Visit (VisitID, UserID),
  FOREIGN KEY (UserID) REFERENCES `User` (UserID),
  FOREIGN KEY (AssignedByClinicianID) REFERENCES Clinician (ClinicianID),
  FOREIGN KEY (TargetMetricCode) REFERENCES Metric (MetricCode),
  CONSTRAINT checkPlanDates CHECK (EndDate IS NULL OR EndDate >= StartDate)
);

CREATE TABLE Prescription (
  SyntheaRow INT UNSIGNED UNIQUE,
  PrescriptionID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  UserID BIGINT UNSIGNED NOT NULL,
  VisitID BIGINT UNSIGNED,
  TreatmentPlanID BIGINT UNSIGNED,
  ClinicianID BIGINT UNSIGNED NOT NULL,
  AuthorRole VARCHAR(16) NOT NULL,
  CoordinatorID BIGINT UNSIGNED,
  CoordinatorRole VARCHAR(16) NOT NULL DEFAULT 'coordinator',
  AlertID BIGINT UNSIGNED,
  DrugName VARCHAR(400) NOT NULL,
  Dose DECIMAL(10,3),
  DoseUnit VARCHAR(24),
  Frequency VARCHAR(40),
  StartDate DATE NOT NULL,
  EndDate DATE,
  Instructions TEXT,
  PRIMARY KEY (PrescriptionID),
  UNIQUE (PrescriptionID, UserID),
  FOREIGN KEY (VisitID, UserID) REFERENCES Visit (VisitID, UserID),
  FOREIGN KEY (UserID) REFERENCES `User` (UserID),
  FOREIGN KEY (TreatmentPlanID, UserID) REFERENCES TreatmentPlan (TreatmentPlanID, UserID),
  FOREIGN KEY (ClinicianID, AuthorRole) REFERENCES Clinician (ClinicianID, Role),
  FOREIGN KEY (CoordinatorID, CoordinatorRole) REFERENCES Clinician (ClinicianID, Role),
  FOREIGN KEY (AlertID, UserID) REFERENCES Alert (AlertID, UserID),
  CONSTRAINT checkPrescriptionAuthor CHECK (AuthorRole IN ('primary', 'specialist')),
  CONSTRAINT checkPrescriptionCoordinator CHECK (CoordinatorRole = 'coordinator'),
  CONSTRAINT checkPrescriptionDose CHECK (Dose > 0),
  CONSTRAINT checkPrescriptionDates CHECK (EndDate IS NULL OR EndDate >= StartDate)
);

CREATE TABLE `Procedure` (
  SyntheaRow INT UNSIGNED UNIQUE,
  ProcedureID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  UserID BIGINT UNSIGNED NOT NULL,
  TreatmentPlanID BIGINT UNSIGNED,
  ClinicianID BIGINT UNSIGNED NOT NULL,
  VisitID BIGINT UNSIGNED,
  Name VARCHAR(400) NOT NULL,
  Code VARCHAR(40),
  PerformedAt DATETIME(6) NOT NULL,
  Notes TEXT,
  PRIMARY KEY (ProcedureID),
  FOREIGN KEY (UserID) REFERENCES `User` (UserID),
  FOREIGN KEY (TreatmentPlanID, UserID) REFERENCES TreatmentPlan (TreatmentPlanID, UserID),
  FOREIGN KEY (VisitID, UserID) REFERENCES Visit (VisitID, UserID),
  FOREIGN KEY (ClinicianID) REFERENCES Clinician (ClinicianID)
);

CREATE TABLE InsurancePlan (
  PlanID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  ProviderName VARCHAR(120) NOT NULL,
  PlanName VARCHAR(120) NOT NULL,
  PRIMARY KEY (PlanID),
  UNIQUE (ProviderName, PlanName)
);

CREATE TABLE Insurance (
  InsuranceID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  UserID BIGINT UNSIGNED NOT NULL,
  PlanID BIGINT UNSIGNED NOT NULL,
  MemberNumber VARCHAR(60) NOT NULL,
  StartDate DATE NOT NULL,
  EndDate DATE,
  PRIMARY KEY (InsuranceID),
  UNIQUE (UserID, PlanID, StartDate),
  UNIQUE (InsuranceID, UserID),
  FOREIGN KEY (UserID) REFERENCES `User` (UserID),
  FOREIGN KEY (PlanID) REFERENCES InsurancePlan (PlanID),
  CONSTRAINT checkInsuranceDates CHECK (EndDate IS NULL OR EndDate >= StartDate)
);

CREATE TABLE Claim (
  ClaimID BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
  PrescriptionID BIGINT UNSIGNED NOT NULL,
  InsuranceID BIGINT UNSIGNED NOT NULL,
  UserID BIGINT UNSIGNED NOT NULL,
  CoordinatorID BIGINT UNSIGNED NOT NULL,
  CoordinatorRole VARCHAR(16) NOT NULL DEFAULT 'coordinator',
  BilledAt DATETIME(6) NOT NULL,
  BilledAmount DECIMAL(12,2) NOT NULL,
  Status VARCHAR(32) NOT NULL,
  PRIMARY KEY (ClaimID),
  FOREIGN KEY (PrescriptionID, UserID) REFERENCES Prescription (PrescriptionID, UserID),
  FOREIGN KEY (InsuranceID, UserID) REFERENCES Insurance (InsuranceID, UserID),
  FOREIGN KEY (CoordinatorID, CoordinatorRole) REFERENCES Clinician (ClinicianID, Role),
  CONSTRAINT checkClaimCoordinator CHECK (CoordinatorRole = 'coordinator'),
  CONSTRAINT checkClaimAmount CHECK (BilledAmount >= 0)
);
