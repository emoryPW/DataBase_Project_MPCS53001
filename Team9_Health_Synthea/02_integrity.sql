DELIMITER $$

CREATE TRIGGER validate_insurance_insert BEFORE INSERT ON `Insurance`
FOR EACH ROW
BEGIN
    DECLARE owner_lock BIGINT UNSIGNED;
    DECLARE conflicting_id BIGINT UNSIGNED DEFAULT NULL;
    -- Serialize concurrent intervals for this patient, including the first one.
    SELECT UserID INTO owner_lock FROM `User` WHERE UserID = NEW.UserID FOR UPDATE;
    SELECT InsuranceID INTO conflicting_id FROM `Insurance`
    WHERE UserID = NEW.UserID AND PlanID = NEW.PlanID
      AND (NEW.EndDate IS NULL OR StartDate <= NEW.EndDate)
      AND (EndDate IS NULL OR NEW.StartDate <= EndDate)
    LIMIT 1 FOR SHARE;
    IF conflicting_id IS NOT NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Overlapping Insurance periods';
    END IF;
END$$

CREATE TRIGGER validate_insurance_update BEFORE UPDATE ON `Insurance`
FOR EACH ROW
BEGIN
    DECLARE owner_lock BIGINT UNSIGNED;
    DECLARE conflicting_id BIGINT UNSIGNED DEFAULT NULL;
    -- Serialize concurrent intervals for this patient, including the first one.
    SELECT UserID INTO owner_lock FROM `User` WHERE UserID = NEW.UserID FOR UPDATE;
    SELECT InsuranceID INTO conflicting_id FROM `Insurance`
    WHERE UserID = NEW.UserID AND PlanID = NEW.PlanID
      AND (NEW.EndDate IS NULL OR StartDate <= NEW.EndDate)
      AND (EndDate IS NULL OR NEW.StartDate <= EndDate)
      AND InsuranceID <> OLD.InsuranceID
    LIMIT 1 FOR SHARE;
    IF conflicting_id IS NOT NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Overlapping Insurance periods';
    END IF;
    IF EXISTS (SELECT 1 FROM Claim WHERE InsuranceID = OLD.InsuranceID AND (DATE(BilledAt) < NEW.StartDate OR DATE(BilledAt) > NEW.EndDate) FOR SHARE) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Coverage change would invalidate a claim';
    END IF;
END$$

CREATE TRIGGER validate_goal_insert BEFORE INSERT ON `Goal`
FOR EACH ROW
BEGIN
    DECLARE owner_lock BIGINT UNSIGNED;
    DECLARE conflicting_id BIGINT UNSIGNED DEFAULT NULL;
    -- Serialize concurrent intervals for this patient, including the first one.
    SELECT UserID INTO owner_lock FROM `User` WHERE UserID = NEW.UserID FOR UPDATE;
    SELECT GoalID INTO conflicting_id FROM `Goal`
    WHERE UserID = NEW.UserID AND MetricCode = NEW.MetricCode
      AND (NEW.EndsAt IS NULL OR StartsAt < NEW.EndsAt)
      AND (EndsAt IS NULL OR NEW.StartsAt < EndsAt)
    LIMIT 1 FOR SHARE;
    IF conflicting_id IS NOT NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Overlapping Goal periods';
    END IF;
END$$

CREATE TRIGGER validate_goal_update BEFORE UPDATE ON `Goal`
FOR EACH ROW
BEGIN
    DECLARE owner_lock BIGINT UNSIGNED;
    DECLARE conflicting_id BIGINT UNSIGNED DEFAULT NULL;
    -- Serialize concurrent intervals for this patient, including the first one.
    SELECT UserID INTO owner_lock FROM `User` WHERE UserID = NEW.UserID FOR UPDATE;
    SELECT GoalID INTO conflicting_id FROM `Goal`
    WHERE UserID = NEW.UserID AND MetricCode = NEW.MetricCode
      AND (NEW.EndsAt IS NULL OR StartsAt < NEW.EndsAt)
      AND (EndsAt IS NULL OR NEW.StartsAt < EndsAt)
      AND GoalID <> OLD.GoalID
    LIMIT 1 FOR SHARE;
    IF conflicting_id IS NOT NULL THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Overlapping Goal periods';
    END IF;
    IF (NEW.StartsAt <> OLD.StartsAt OR NOT (NEW.EndsAt <=> OLD.EndsAt) OR NEW.LowerBound <> OLD.LowerBound OR NEW.UpperBound <> OLD.UpperBound) AND EXISTS (SELECT 1 FROM Alert WHERE GoalID = OLD.GoalID FOR SHARE) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Goal already used for an alert';
    END IF;
END$$

CREATE TRIGGER validate_alert_insert BEFORE INSERT ON `Alert`
FOR EACH ROW
BEGIN
    DECLARE obs_time, goal_start, goal_end DATETIME(6);
    DECLARE obs_value, low_value, high_value DECIMAL(14,4);
    SELECT ObservedAt, Value INTO obs_time, obs_value FROM Reading WHERE ReadingID = NEW.ReadingID FOR SHARE;
    SELECT StartsAt, EndsAt, LowerBound, UpperBound INTO goal_start, goal_end, low_value, high_value FROM Goal WHERE GoalID = NEW.GoalID FOR SHARE;
    IF obs_time < goal_start OR obs_time >= goal_end OR NEW.RaisedAt < obs_time OR obs_value BETWEEN low_value AND high_value THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Alert must follow an out-of-range reading within its goal interval';
    END IF;
END$$

CREATE TRIGGER validate_alert_update BEFORE UPDATE ON `Alert`
FOR EACH ROW
BEGIN
    DECLARE obs_time, goal_start, goal_end DATETIME(6);
    DECLARE obs_value, low_value, high_value DECIMAL(14,4);
    SELECT ObservedAt, Value INTO obs_time, obs_value FROM Reading WHERE ReadingID = NEW.ReadingID FOR SHARE;
    SELECT StartsAt, EndsAt, LowerBound, UpperBound INTO goal_start, goal_end, low_value, high_value FROM Goal WHERE GoalID = NEW.GoalID FOR SHARE;
    IF obs_time < goal_start OR obs_time >= goal_end OR NEW.RaisedAt < obs_time OR obs_value BETWEEN low_value AND high_value THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Alert must follow an out-of-range reading within its goal interval';
    END IF;
END$$

CREATE TRIGGER validate_claim_insert BEFORE INSERT ON `Claim`
FOR EACH ROW
BEGIN
    DECLARE first_day, last_day DATE;
    SELECT StartDate, EndDate INTO first_day, last_day FROM Insurance WHERE InsuranceID = NEW.InsuranceID FOR SHARE;
    IF DATE(NEW.BilledAt) < first_day OR DATE(NEW.BilledAt) > last_day THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Billing date outside enrollment';
    END IF;
END$$

CREATE TRIGGER validate_claim_update BEFORE UPDATE ON `Claim`
FOR EACH ROW
BEGIN
    DECLARE first_day, last_day DATE;
    SELECT StartDate, EndDate INTO first_day, last_day FROM Insurance WHERE InsuranceID = NEW.InsuranceID FOR SHARE;
    IF DATE(NEW.BilledAt) < first_day OR DATE(NEW.BilledAt) > last_day THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Billing date outside enrollment';
    END IF;
END$$

CREATE TRIGGER validate_review_insert BEFORE INSERT ON `Review`
FOR EACH ROW
BEGIN
    DECLARE contact_time DATETIME(6);
    IF NEW.ContactID IS NOT NULL THEN
        SELECT ContactedAt INTO contact_time FROM Contact WHERE ContactID = NEW.ContactID FOR SHARE;
    END IF;
    IF NEW.ReviewedAt < contact_time THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Review precedes its contact';
    END IF;
END$$

CREATE TRIGGER validate_review_update BEFORE UPDATE ON `Review`
FOR EACH ROW
BEGIN
    DECLARE contact_time DATETIME(6);
    IF NEW.ContactID IS NOT NULL THEN
        SELECT ContactedAt INTO contact_time FROM Contact WHERE ContactID = NEW.ContactID FOR SHARE;
    END IF;
    IF NEW.ReviewedAt < contact_time THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Review precedes its contact';
    END IF;
END$$

CREATE TRIGGER guard_contact BEFORE UPDATE ON `Contact`
FOR EACH ROW
BEGIN
    IF NEW.ContactedAt <> OLD.ContactedAt AND EXISTS (SELECT 1 FROM Review WHERE ContactID = OLD.ContactID AND ReviewedAt < NEW.ContactedAt FOR SHARE) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Contact would follow its review';
    END IF;
END$$

CREATE TRIGGER guard_reading BEFORE UPDATE ON `Reading`
FOR EACH ROW
BEGIN
    IF (NEW.Value <> OLD.Value OR NEW.ObservedAt <> OLD.ObservedAt) AND EXISTS (SELECT 1 FROM Alert WHERE ReadingID = OLD.ReadingID FOR SHARE) THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Alerted reading is already in use';
    END IF;
END$$

CREATE TRIGGER guard_device BEFORE UPDATE ON `Device`
FOR EACH ROW
BEGIN
    IF NEW.UserID <> OLD.UserID THEN
        SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Create a new device record for a new owner';
    END IF;
END$$

DELIMITER ;
