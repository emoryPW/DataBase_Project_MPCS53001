-- MySQL 8.4. Select a new empty database before running this script.

CREATE TABLE `Clinician` (
    SourceUUID CHAR(36) UNIQUE,
    SyntheaRow INT UNSIGNED UNIQUE COMMENT '1-based CSV data row excluding header',
    ClinicianID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    Name VARCHAR(120) NOT NULL,
    Role VARCHAR(16) NOT NULL CHECK (Role IN ('primary', 'specialist', 'coordinator')),
    Specialty VARCHAR(100),
    UNIQUE (ClinicianID, Role)
) ENGINE=InnoDB;

CREATE TABLE `User` (
    SyntheaRow INT UNSIGNED UNIQUE COMMENT '1-based CSV data row excluding header',
    UserID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    SourceDataset VARCHAR(64) NOT NULL,
    SourceSubject VARCHAR(128) NOT NULL,
    Name VARCHAR(120) NOT NULL,
    Sex VARCHAR(24),
    DOB DATE,
    Height DECIMAL(6,2) CHECK (Height > 0) COMMENT 'cm',
    Weight DECIMAL(7,2) CHECK (Weight > 0) COMMENT 'kg',
    BloodType VARCHAR(8),
    Email VARCHAR(254),
    Phone VARCHAR(32),
    PrimaryClinicianID BIGINT UNSIGNED NOT NULL,
    PrimarySince DATE NOT NULL,
    PrimaryRole VARCHAR(16) NOT NULL DEFAULT 'primary' CHECK (PrimaryRole = 'primary'),
    UNIQUE (SourceDataset, SourceSubject),
    FOREIGN KEY (PrimaryClinicianID, PrimaryRole) REFERENCES `Clinician` (ClinicianID, Role)
) ENGINE=InnoDB;

CREATE TABLE `CareTeamMember` (
    UserID BIGINT UNSIGNED NOT NULL,
    ClinicianID BIGINT UNSIGNED NOT NULL,
    ClinicianRole VARCHAR(16) NOT NULL CHECK (ClinicianRole IN ('specialist', 'coordinator')),
    Since DATE NOT NULL,
    PRIMARY KEY (UserID, ClinicianID),
    FOREIGN KEY (UserID) REFERENCES `User` (UserID),
    FOREIGN KEY (ClinicianID, ClinicianRole) REFERENCES `Clinician` (ClinicianID, Role)
) ENGINE=InnoDB;

CREATE VIEW Follows AS
SELECT UserID, PrimaryClinicianID AS ClinicianID, PrimarySince AS Since FROM `User`
UNION ALL
SELECT UserID, ClinicianID, Since FROM CareTeamMember;

CREATE TABLE `Metric` (
    MetricCode VARCHAR(40) PRIMARY KEY,
    Label VARCHAR(100) NOT NULL,
    Unit VARCHAR(32) NOT NULL
) ENGINE=InnoDB;

CREATE TABLE `Device` (
    DeviceID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    UserID BIGINT UNSIGNED NOT NULL,
    Type VARCHAR(80) NOT NULL,
    IssueDate DATE NOT NULL,
    EndDate DATE,
    CHECK (EndDate IS NULL OR EndDate >= IssueDate),
    UNIQUE (DeviceID, UserID),
    FOREIGN KEY (UserID) REFERENCES `User` (UserID)
) ENGINE=InnoDB;

CREATE TABLE `Reading` (
    ReadingID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    DeviceID BIGINT UNSIGNED NOT NULL,
    UserID BIGINT UNSIGNED NOT NULL,
    MetricCode VARCHAR(40) NOT NULL,
    ObservedAt DATETIME(6) NOT NULL COMMENT 'UTC instant',
    Value DECIMAL(14,4) NOT NULL,
    TimeBasis VARCHAR(40) NOT NULL COMMENT 'source time basis before conversion',
    UNIQUE (DeviceID, MetricCode, ObservedAt),
    UNIQUE (ReadingID, UserID, MetricCode),
    FOREIGN KEY (DeviceID, UserID) REFERENCES `Device` (DeviceID, UserID),
    FOREIGN KEY (MetricCode) REFERENCES `Metric` (MetricCode)
) ENGINE=InnoDB;

CREATE TABLE `Goal` (
    GoalID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    UserID BIGINT UNSIGNED NOT NULL,
    ClinicianID BIGINT UNSIGNED NOT NULL,
    AuthorRole VARCHAR(16) NOT NULL CHECK (AuthorRole IN ('primary', 'specialist')),
    MetricCode VARCHAR(40) NOT NULL,
    LowerBound DECIMAL(14,4) NOT NULL,
    UpperBound DECIMAL(14,4) NOT NULL,
    StartsAt DATETIME(6) NOT NULL,
    EndsAt DATETIME(6),
    CHECK (LowerBound <= UpperBound),
    CHECK (EndsAt IS NULL OR EndsAt > StartsAt),
    UNIQUE (GoalID, UserID, MetricCode),
    INDEX (UserID, MetricCode, StartsAt),
    FOREIGN KEY (MetricCode) REFERENCES `Metric` (MetricCode),
    FOREIGN KEY (UserID) REFERENCES `User` (UserID),
    FOREIGN KEY (ClinicianID, AuthorRole) REFERENCES `Clinician` (ClinicianID, Role)
) ENGINE=InnoDB;

CREATE TABLE `Alert` (
    AlertID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    ReadingID BIGINT UNSIGNED NOT NULL UNIQUE,
    GoalID BIGINT UNSIGNED NOT NULL,
    UserID BIGINT UNSIGNED NOT NULL,
    MetricCode VARCHAR(40) NOT NULL,
    RaisedAt DATETIME(6) NOT NULL,
    Severity VARCHAR(24) NOT NULL,
    Status VARCHAR(24) NOT NULL,
    UNIQUE (AlertID, UserID),
    FOREIGN KEY (ReadingID, UserID, MetricCode) REFERENCES `Reading` (ReadingID, UserID, MetricCode),
    FOREIGN KEY (GoalID, UserID, MetricCode) REFERENCES `Goal` (GoalID, UserID, MetricCode)
) ENGINE=InnoDB;

CREATE TABLE `Contact` (
    ContactID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    UserID BIGINT UNSIGNED NOT NULL,
    ClinicianID BIGINT UNSIGNED NOT NULL,
    AlertID BIGINT UNSIGNED,
    ContactedAt DATETIME(6) NOT NULL,
    Channel VARCHAR(40) NOT NULL,
    Purpose VARCHAR(100) NOT NULL,
    Status VARCHAR(32) NOT NULL,
    Note TEXT,
    UNIQUE (ContactID, UserID),
    FOREIGN KEY (UserID) REFERENCES `User` (UserID),
    FOREIGN KEY (ClinicianID) REFERENCES `Clinician` (ClinicianID),
    FOREIGN KEY (AlertID, UserID) REFERENCES `Alert` (AlertID, UserID)
) ENGINE=InnoDB;

CREATE TABLE `Review` (
    ReviewID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    UserID BIGINT UNSIGNED NOT NULL,
    ClinicianID BIGINT UNSIGNED NOT NULL,
    AuthorRole VARCHAR(16) NOT NULL DEFAULT 'primary' CHECK (AuthorRole = 'primary'),
    ContactID BIGINT UNSIGNED UNIQUE,
    ReviewedAt DATETIME(6) NOT NULL,
    Summary TEXT NOT NULL,
    FOREIGN KEY (UserID) REFERENCES `User` (UserID),
    FOREIGN KEY (ClinicianID, AuthorRole) REFERENCES `Clinician` (ClinicianID, Role),
    FOREIGN KEY (ContactID, UserID) REFERENCES `Contact` (ContactID, UserID)
) ENGINE=InnoDB;

CREATE TABLE `Visit` (
    SourceUUID CHAR(36) UNIQUE,
    SyntheaRow INT UNSIGNED UNIQUE COMMENT '1-based CSV data row excluding header',
    VisitID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    UserID BIGINT UNSIGNED NOT NULL,
    ClinicianID BIGINT UNSIGNED NOT NULL,
    StartsAt DATETIME(6) NOT NULL,
    EndsAt DATETIME(6) NOT NULL,
    Status VARCHAR(32) NOT NULL,
    CHECK (EndsAt > StartsAt),
    UNIQUE (VisitID, UserID),
    FOREIGN KEY (UserID) REFERENCES `User` (UserID),
    FOREIGN KEY (ClinicianID) REFERENCES `Clinician` (ClinicianID)
) ENGINE=InnoDB;

CREATE TABLE `UserHistory` (
    SyntheaRow INT UNSIGNED UNIQUE COMMENT '1-based CSV data row excluding header',
    HistoryID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    UserID BIGINT UNSIGNED NOT NULL,
    VisitID BIGINT UNSIGNED,
    FOREIGN KEY (VisitID, UserID) REFERENCES `Visit` (VisitID, UserID),
    Category VARCHAR(40) NOT NULL,
    Event VARCHAR(160) NOT NULL,
    Detail TEXT,
    Status VARCHAR(32) NOT NULL,
    OnsetDate DATE,
    EndDate DATE,
    CHECK (OnsetDate IS NULL OR EndDate IS NULL OR EndDate >= OnsetDate),
    FOREIGN KEY (UserID) REFERENCES `User` (UserID)
) ENGINE=InnoDB;

CREATE TABLE `TreatmentPlan` (
    SourceUUID CHAR(36) UNIQUE,
    SyntheaRow INT UNSIGNED UNIQUE COMMENT '1-based CSV data row excluding header',
    TreatmentPlanID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    UserID BIGINT UNSIGNED NOT NULL,
    VisitID BIGINT UNSIGNED,
    FOREIGN KEY (VisitID, UserID) REFERENCES `Visit` (VisitID, UserID),
    AssignedByClinicianID BIGINT UNSIGNED NOT NULL,
    Name VARCHAR(120) NOT NULL,
    TargetMetricCode VARCHAR(40),
    Description TEXT,
    StartDate DATE NOT NULL,
    EndDate DATE,
    Status VARCHAR(32) NOT NULL,
    CHECK (EndDate IS NULL OR EndDate >= StartDate),
    UNIQUE (TreatmentPlanID, UserID),
    FOREIGN KEY (UserID) REFERENCES `User` (UserID),
    FOREIGN KEY (AssignedByClinicianID) REFERENCES `Clinician` (ClinicianID),
    FOREIGN KEY (TargetMetricCode) REFERENCES `Metric` (MetricCode)
) ENGINE=InnoDB;

CREATE TABLE `Prescription` (
    SyntheaRow INT UNSIGNED UNIQUE COMMENT '1-based CSV data row excluding header',
    PrescriptionID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    UserID BIGINT UNSIGNED NOT NULL,
    VisitID BIGINT UNSIGNED,
    FOREIGN KEY (VisitID, UserID) REFERENCES `Visit` (VisitID, UserID),
    TreatmentPlanID BIGINT UNSIGNED,
    ClinicianID BIGINT UNSIGNED NOT NULL,
    AuthorRole VARCHAR(16) NOT NULL CHECK (AuthorRole IN ('primary', 'specialist')),
    CoordinatorID BIGINT UNSIGNED,
    CoordinatorRole VARCHAR(16) NOT NULL DEFAULT 'coordinator' CHECK (CoordinatorRole = 'coordinator'),
    AlertID BIGINT UNSIGNED,
    DrugName VARCHAR(400) NOT NULL,
    Dose DECIMAL(10,3) CHECK (Dose > 0),
    DoseUnit VARCHAR(24),
    Frequency VARCHAR(40),
    StartDate DATE NOT NULL,
    EndDate DATE,
    Instructions TEXT,
    CHECK (EndDate IS NULL OR EndDate >= StartDate),
    UNIQUE (PrescriptionID, UserID),
    FOREIGN KEY (UserID) REFERENCES `User` (UserID),
    FOREIGN KEY (TreatmentPlanID, UserID) REFERENCES `TreatmentPlan` (TreatmentPlanID, UserID),
    FOREIGN KEY (ClinicianID, AuthorRole) REFERENCES `Clinician` (ClinicianID, Role),
    FOREIGN KEY (CoordinatorID, CoordinatorRole) REFERENCES `Clinician` (ClinicianID, Role),
    FOREIGN KEY (AlertID, UserID) REFERENCES `Alert` (AlertID, UserID)
) ENGINE=InnoDB;

CREATE TABLE `Procedure` (
    SyntheaRow INT UNSIGNED UNIQUE COMMENT '1-based CSV data row excluding header',
    ProcedureID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    UserID BIGINT UNSIGNED NOT NULL,
    TreatmentPlanID BIGINT UNSIGNED,
    ClinicianID BIGINT UNSIGNED NOT NULL,
    VisitID BIGINT UNSIGNED,
    Name VARCHAR(400) NOT NULL,
    Code VARCHAR(40),
    PerformedAt DATETIME(6) NOT NULL,
    Notes TEXT,
    FOREIGN KEY (UserID) REFERENCES `User` (UserID),
    FOREIGN KEY (TreatmentPlanID, UserID) REFERENCES `TreatmentPlan` (TreatmentPlanID, UserID),
    FOREIGN KEY (VisitID, UserID) REFERENCES `Visit` (VisitID, UserID),
    FOREIGN KEY (ClinicianID) REFERENCES `Clinician` (ClinicianID)
) ENGINE=InnoDB;

CREATE TABLE `InsurancePlan` (
    PlanID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    ProviderName VARCHAR(120) NOT NULL,
    PlanName VARCHAR(120) NOT NULL,
    UNIQUE (ProviderName, PlanName)
) ENGINE=InnoDB;

CREATE TABLE `Insurance` (
    InsuranceID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    UserID BIGINT UNSIGNED NOT NULL,
    PlanID BIGINT UNSIGNED NOT NULL,
    MemberNumber VARCHAR(60) NOT NULL,
    StartDate DATE NOT NULL,
    EndDate DATE,
    CHECK (EndDate IS NULL OR EndDate >= StartDate),
    UNIQUE (UserID, PlanID, StartDate),
    UNIQUE (InsuranceID, UserID),
    FOREIGN KEY (UserID) REFERENCES `User` (UserID),
    FOREIGN KEY (PlanID) REFERENCES `InsurancePlan` (PlanID)
) ENGINE=InnoDB;

CREATE TABLE `Claim` (
    ClaimID BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
    PrescriptionID BIGINT UNSIGNED NOT NULL,
    InsuranceID BIGINT UNSIGNED NOT NULL,
    UserID BIGINT UNSIGNED NOT NULL,
    CoordinatorID BIGINT UNSIGNED NOT NULL,
    CoordinatorRole VARCHAR(16) NOT NULL DEFAULT 'coordinator' CHECK (CoordinatorRole = 'coordinator'),
    BilledAt DATETIME(6) NOT NULL,
    BilledAmount DECIMAL(12,2) NOT NULL CHECK (BilledAmount >= 0),
    Status VARCHAR(32) NOT NULL,
    FOREIGN KEY (PrescriptionID, UserID) REFERENCES `Prescription` (PrescriptionID, UserID),
    FOREIGN KEY (InsuranceID, UserID) REFERENCES `Insurance` (InsuranceID, UserID),
    FOREIGN KEY (CoordinatorID, CoordinatorRole) REFERENCES `Clinician` (ClinicianID, Role)
) ENGINE=InnoDB;
